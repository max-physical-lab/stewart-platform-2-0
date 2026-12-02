#!/usr/bin/perl
# flock(1) for the Linux branch of tools/lockf.sh, on a machine that has no util-linux (a Mac): the forms the shim uses, with the same
# lock. `flock [-E n] [-n] [-w s] file|fd [command…]`: a file is opened for append, an fd number is the caller's own open file (its lock is
# the shell's, held until the shell exits, as flock(1) does for a number). flock(2) locks belong to the open file description, so two
# opens of one inode conflict, as they do under flock(1). The command runs in a child (flock(1) forks too): perl closes its handles on exec,
# which would drop the lock. Tests put this on PATH as `flock` (tests/lockf_box.py).
use strict;
use warnings;
use Fcntl qw(:flock);
use Time::HiRes qw(time sleep);
use POSIX ();

my ($conflict, $nb, $wait) = (1, 0, undef);
while (@ARGV && $ARGV[0] =~ /^-/) {
    my $a = shift @ARGV;
    if ($a eq '-E') { $conflict = shift @ARGV }
    elsif ($a eq '-n') { $nb = 1 }
    elsif ($a eq '-w') { $wait = shift @ARGV }
    else { die "flock shim: unsupported option $a\n" }
}
my $target = shift @ARGV // die "flock shim: no file or fd\n";
my $fh;
if ($target =~ /^\d+$/) {
    open($fh, '>>&=', $target) or die "flock shim: fd $target: $!\n";
} else {
    open($fh, '>>', $target) or die "flock shim: $target: $!\n";
}
my $end = defined $wait ? time + $wait : undef;
while (!flock($fh, LOCK_EX | LOCK_NB)) {
    if ($nb || (defined $end && time >= $end)) { exit $conflict }
    sleep 0.01;
}
if (@ARGV) {
    my $pid = fork // die "flock shim: fork: $!\n";
    if ($pid == 0) { exec @ARGV; warn "flock shim: $ARGV[0]: $!\n"; POSIX::_exit(127) }
    waitpid($pid, 0);
    exit($? & 127 ? 128 + ($? & 127) : $? >> 8);
}
exit 0;
