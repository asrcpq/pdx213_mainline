# Helpers for bringup.sh and wifi.sh, uploaded to /tmp/common.sh.
die() {
	echo "$(basename $0): $*" >&2
	exit 1
}

# A daemon that dies right after its start looks like a missing one, so check that it is alive.
daemon() {
	name=$1
	shift
	"$@" > /tmp/$name.log 2>&1 < /dev/null &
	pid=$!
	sleep 1
	kill -0 $pid 2>/dev/null || { cat /tmp/$name.log; die "$name died"; }
}
