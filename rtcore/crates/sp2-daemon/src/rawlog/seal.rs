//! Sealing a closed raw-log segment: gzip, read back, compare, then replace; and the sweep of what a dead writer left open.

use std::fs::{self, File};
use std::io::{self, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::mpsc;

use flate2::Compression;
use flate2::read::GzDecoder;
use flate2::write::GzEncoder;

use crate::diag::warn;

use super::parent_dir;

/// gzip level of sealed segments.
const GZIP_LEVEL: u32 = 1;

pub(super) fn run_sealer(dir: &Path, parts: mpsc::Receiver<PathBuf>) {
    sweep(dir);
    for part in parts {
        if let Err(e) = seal(&part) {
            warn(&format!(
                "sp2-daemon raw log: cannot seal {}: {e}; it stays a .part and the next start's sweep seals it",
                part.display()
            ));
        }
    }
}

/// `<base>.<n>` with `.<ext>` after it (`part` or `gz`); an empty `ext` is the plain segment name.
/// Seals one closed segment: `<base>.<n>.part` becomes `<base>.<n>.gz`. A segment another process has sealed meanwhile
/// is not an error.
pub(crate) fn seal(part: &Path) -> io::Result<()> {
    let file = match File::open(part) {
        Ok(file) => file,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(()),
        Err(e) => return Err(e),
    };
    file.lock()?;
    seal_locked(&file, part)
}

/// Seals a segment whose lock `src` holds: gzip to a temporary, read it back and compare, then rename and remove the
/// original. A failure at any step keeps the original.
fn seal_locked(src: &File, part: &Path) -> io::Result<()> {
    let name = part
        .to_str()
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "segment name is not UTF-8"))?;
    let stem = name
        .strip_suffix(".part")
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "not a .part segment"))?;
    let dst = PathBuf::from(format!("{stem}.gz"));
    let tmp = PathBuf::from(format!("{stem}.gz.part"));

    let meta = src.metadata()?;
    let mut data = Vec::new();
    let mut reader: &File = src;
    reader.read_to_end(&mut data)?;
    let packed = gzip(&data)?;
    {
        let mut out = File::create(&tmp)?;
        out.write_all(&packed)?;
        out.sync_all()?;
    }
    if gunzip(&fs::read(&tmp)?)? != data {
        let _ = fs::remove_file(&tmp);
        return Err(io::Error::other(
            "the compressed copy does not read back to the same bytes",
        ));
    }
    fs::set_permissions(&tmp, meta.permissions())?;
    File::options()
        .write(true)
        .open(&tmp)?
        .set_modified(meta.modified()?)?;
    fs::rename(&tmp, &dst)?;
    File::open(parent_dir(part))?.sync_all()?;
    fs::remove_file(part)
}

/// Seals the segments a dead writer left open in `dir`: each `<base>.raw.<n>.part` that no one
/// holds the lock of and that has bytes. An empty one stays, since its writer may not have locked it yet.
pub(super) fn sweep(dir: &Path) {
    let Ok(entries) = fs::read_dir(dir) else {
        return;
    };
    for entry in entries.flatten() {
        let part = entry.path();
        let Some(name) = part.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        if !is_open_segment_name(name) {
            continue;
        }
        let Ok(file) = File::open(&part) else {
            continue;
        };
        // Held by a live writer (or gone since listed): leave it alone.
        if file.try_lock().is_err() {
            continue;
        }
        if !file.metadata().is_ok_and(|m| m.len() > 0) {
            continue;
        }
        if let Err(e) = seal_locked(&file, &part) {
            warn(&format!(
                "sp2-daemon raw log: cannot seal {}: {e}; it stays a .part",
                part.display()
            ));
        }
    }
}

/// `…raw.<digits>.part`, the name `sweep` looks at.
pub(super) fn is_open_segment_name(name: &str) -> bool {
    let Some(stem) = name.strip_suffix(".part") else {
        return false;
    };
    let Some((_, n)) = stem.rsplit_once(".raw.") else {
        return false;
    };
    !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit())
}

fn gzip(data: &[u8]) -> io::Result<Vec<u8>> {
    let mut enc = GzEncoder::new(Vec::new(), Compression::new(GZIP_LEVEL));
    enc.write_all(data)?;
    enc.finish()
}

pub(super) fn gunzip(packed: &[u8]) -> io::Result<Vec<u8>> {
    let mut out = Vec::new();
    GzDecoder::new(packed).read_to_end(&mut out)?;
    Ok(out)
}
