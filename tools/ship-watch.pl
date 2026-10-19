# perl tools/ship-watch.pl <label> <pidfile>  (a pipe stage: stdin -> stdout, byte for byte)
# Watches the upload it carries (tools/cloud-ship.sh) and kills it when it is stuck:
#   - no byte accepted downstream for SP2_SHIP_STALL_SECS (120), or
#   - fewer than SP2_SHIP_MIN_BPS (20000: oscar's whole uplink is ~270 kB/s, so only a trickle is "stuck") bytes/s over the last SP2_SHIP_SLOW_SECS (300).
# Progress = bytes the next stage (ssh) took off the pipe, so a saturated uplink shows here.
# <pidfile> holds the pid of the subshell running ssh; on a kill its children and it get TERM.
# Exit 75 with a line on stderr when it killed; 0 at EOF. Core perl only (Darwin and Linux).
use strict; use warnings; use Time::HiRes qw(time);
my ($label, $pidfile) = @ARGV;
my $stall = $ENV{SP2_SHIP_STALL_SECS} || 120;
my $slow  = $ENV{SP2_SHIP_SLOW_SECS} || 300;
my $min   = $ENV{SP2_SHIP_MIN_BPS} || 20_000;
my $t0 = time; my $last = $t0; my $total = 0;
my @hist = ([$t0, 0]);  # (time, total) samples, one a tick
sub die_stuck {
  my ($why, $bps) = @_;
  printf STDERR "cloud-ship: upload of assets %s stalled (%s, %.0f kB/s); oscar's uplink is saturated\n", $label, $why, $bps / 1000;
  if (open my $f, '<', $pidfile) {
    my $p = <$f>; chomp $p if defined $p;
    if ($p && $p =~ /^\d+$/) { system('pkill', '-TERM', '-P', $p); kill 'TERM', $p; }
  }
  exit 75;
}
$SIG{PIPE} = 'IGNORE';
$SIG{ALRM} = sub {
  my $now = time;
  push @hist, [$now, $total];
  shift @hist while @hist > 1 && $now - $hist[1][0] >= $slow;
  my $bps = ($total - $hist[0][1]) / (($now - $hist[0][0]) || 1);
  die_stuck(sprintf('no progress for %d s', $now - $last), $bps) if $now - $last >= $stall;
  die_stuck(sprintf('under %.1f MB/s for %d s', $min / 1e6, $now - $hist[0][0]), $bps)
    if $now - $hist[0][0] >= $slow - 1 && $bps < $min;
  alarm 1;
};
alarm 1;
my $buf;
while (1) {
  my $n = sysread(STDIN, $buf, 65536);
  if (!defined $n) { next if $!{EINTR}; exit 1; }
  last if $n == 0;
  my $off = 0;
  while ($off < $n) {
    my $w = syswrite(STDOUT, $buf, $n - $off, $off);
    if (!defined $w) { next if $!{EINTR}; exit 1; }
    $off += $w; $total += $w; $last = time;
  }
}
alarm 0;
exit 0;
