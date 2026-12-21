#!/bin/sh
# Runs on the phone after bringup.sh: connects wlan0 to the network in the wpa_supplicant configuration and gets an address by DHCP. Can be run again.
. /tmp/common.sh
conf=/etc/wpa_supplicant/wpa_supplicant.conf
ctrl=/var/run/wpa_supplicant

i=0
while [ ! -e /sys/class/net/wlan0 ]; do
	i=$((i + 1))
	[ $i -lt 90 ] || die "no wlan0 after 90 s"
	sleep 1
done
ip link set wlan0 up
if ! wpa_cli -p $ctrl -iwlan0 status > /dev/null 2>&1; then
	mkdir -p $ctrl
	daemon wpa_supplicant wpa_supplicant -Dnl80211 -iwlan0 -c$conf
fi
i=0
until wpa_cli -p $ctrl -iwlan0 status 2>/dev/null | grep -q wpa_state=COMPLETED; do
	i=$((i + 1))
	[ $i -lt 30 ] || die "not associated after 30 s"
	sleep 1
done
ip -4 -o addr show dev wlan0 | grep -q inet || udhcpc -i wlan0 -n -q || die "no DHCP lease"
ip -4 addr show dev wlan0
