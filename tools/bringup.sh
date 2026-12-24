#!/bin/sh
# Runs on the phone once the tools are extracted: brings up the modem. Wi-Fi association is done by wifi.sh.
# The start order is the one that worked before: tqftpserv, rmtfs, ta-service, mlog-service, IPA bind, then the remote processors adsp, cdsp and modem.
# The proprietary firmware is built from the phone's modem partition and the IPA files that bringup.py uploaded to /tmp/ipa.
fw=/lib/firmware/qcom/sm6350/sony/pdx213
by=/dev/disk/by-partlabel

. /tmp/common.sh

mkdir -p $by $fw /mnt/modem /var/lib
for uevent in /sys/class/block/*/uevent; do
	name=$(sed -n 's/^PARTNAME=//p' $uevent)
	[ -n "$name" ] && ln -sf /dev/$(basename ${uevent%/uevent}) $by/$name
done

mountpoint -q /mnt/modem || mount -t vfat -o ro $by/modem_a /mnt/modem || die "cannot mount modem_a"
for n in adsp cdsp modem; do
	pil-squasher $fw/$n.mbn /mnt/modem/image/$n.mdt || die "cannot squash $n"
done
ln -sf /mnt/modem/image/modem_pr $fw/modem_pr
ln -sf /mnt/modem/image/wlanmdsp.mbn $fw/wlanmdsp.mbn

pil-squasher $fw/ipa_fws.mbn /tmp/ipa/lagoon_ipa_fws.mdt || die "cannot squash ipa_fws"

daemon tqftpserv tqftpserv
daemon rmtfs rmtfs -r -P -o $by
daemon ta-service ta-service $by/TA
daemon mlog-service mlog-service

sleep 2
# IPA has to be bound before the modem starts, or the modem stalls; it may already be bound.
echo 1e40000.ipa > /sys/bus/platform/drivers/ipa/bind 2>/dev/null
sleep 3
for n in adsp cdsp modem; do
	rproc=$(grep -l "/$n.mbn\$" /sys/class/remoteproc/*/firmware)
	[ -n "$rproc" ] || die "no remoteproc for $n"
	echo start > ${rproc%/firmware}/state || die "cannot start $n"
done
