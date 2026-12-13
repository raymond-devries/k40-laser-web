#!/bin/sh
# Write a Raspberry Pi SD card that joins your Wi-Fi on first boot and installs the K40 web UI from GitHub.
# macOS only (uses diskutil). Run from anywhere: sh pi/write-card.sh
# Then put the card in the Pi, power it up, wait ~10 minutes, and open http://k40.local:8040
set -eu

IMAGE_URL=https://downloads.raspberrypi.com/raspios_lite_arm64_latest
CACHE="$HOME/Library/Caches/k40-pi"
REPO=https://github.com/raymond-devries/k40-laser-web

# --- questions -------------------------------------------------------------------------------
printf "Wi-Fi name (2.4 GHz; a Pi 3 can't see 5 GHz networks): "; read -r SSID
printf "Wi-Fi password: "; stty -echo; read -r PSK; stty echo; echo
printf "Wi-Fi country code [US]: "; read -r COUNTRY; COUNTRY=${COUNTRY:-US}
KEYFILE=$HOME/.ssh/id_ed25519.pub; [ -f "$KEYFILE" ] || KEYFILE=$HOME/.ssh/id_rsa.pub
if [ -f "$KEYFILE" ]; then KEY=$(cat "$KEYFILE"); echo "SSH login for pi@k40.local: $KEYFILE"
else KEY=""; echo "No SSH key in ~/.ssh: you won't be able to log in to the Pi (the web UI still works)."; fi

echo; diskutil list external physical
printf "SD card to ERASE, e.g. disk5: "; read -r DISK
DISK=${DISK#/dev/}
case "$DISK" in disk[0-9]*) ;; *) echo "Not a disk name: $DISK"; exit 1 ;; esac
# Refuse internal disks: a typo must not wipe the Mac.
diskutil info "$DISK" | grep -Eq 'Device Location: +External|Removable Media: +(Removable|Yes)' \
  || { echo "$DISK is not an external/removable disk; refusing."; exit 1; }
diskutil info "$DISK" | grep -E 'Media Name|Disk Size'
printf "Type %s again to erase it: " "$DISK"; read -r AGAIN
[ "$AGAIN" = "$DISK" ] || { echo "Cancelled."; exit 1; }

# --- image (downloaded once, checksum-verified) ------------------------------------------------
mkdir -p "$CACHE"
URL=$(curl -sfIL -o /dev/null -w '%{url_effective}' "$IMAGE_URL")
IMG="$CACHE/$(basename "$URL")"
if [ ! -f "$IMG" ]; then
  echo "Downloading $(basename "$URL")…"
  curl -fL --progress-bar -o "$IMG.part" "$URL"
  mv "$IMG.part" "$IMG"
fi
WANT=$(curl -sfL "$URL.sha256" | cut -d' ' -f1)
GOT=$(shasum -a 256 "$IMG" | cut -d' ' -f1)
[ -n "$WANT" ] && [ "$WANT" = "$GOT" ] || { rm -f "$IMG"; echo "Checksum mismatch; deleted the download, run again."; exit 1; }

# --- write -------------------------------------------------------------------------------------
diskutil unmountDisk "/dev/$DISK"
echo "Writing card (asks for your Mac password; takes a few minutes)…"
xz -dc "$IMG" | sudo dd of="/dev/r$DISK" bs=4m
sync

diskutil mountDisk "/dev/$DISK" >/dev/null 2>&1 || true
sleep 3
BOOT=$(diskutil info "${DISK}s1" | sed -n 's/^ *Mount Point: *//p')
[ -n "$BOOT" ] && [ -f "$BOOT/cmdline.txt" ] || { echo "Couldn't mount the card's boot partition."; exit 1; }

# --- first-boot settings (cloud-init) ----------------------------------------------------------
yq() { printf '"%s"' "$(printf %s "$1" | sed 's/\\/\\\\/g; s/"/\\"/g')"; }  # YAML double-quoted string

cat > "$BOOT/network-config" <<EOF
network:
  version: 2
  wifis:
    wlan0:
      dhcp4: true
      optional: false
      regulatory-domain: $(yq "$COUNTRY")
      access-points:
        $(yq "$SSID"):
          password: $(yq "$PSK")
EOF

cat > "$BOOT/user-data" <<EOF
#cloud-config
hostname: k40
manage_etc_hosts: true
users:
- name: pi
  groups: users,adm,dialout,audio,netdev,video,plugdev,input,gpio,sudo
  shell: /bin/bash
  lock_passwd: true
  sudo: ALL=(ALL) NOPASSWD:ALL
  ssh_authorized_keys: [$( [ -n "$KEY" ] && yq "$KEY" )]
ssh_pwauth: false
packages: [git, libusb-1.0-0]
runcmd:
- systemctl enable --now ssh
# Wi-Fi can be slow to come up: retry the clone for ~5 minutes. Log: /var/log/cloud-init-output.log
- su - pi -c 'for i in \$(seq 30); do git clone $REPO k40 && break; sleep 10; done; sh k40/pi/install.sh'
EOF

diskutil eject "/dev/$DISK"
echo "Done. Put the card in the Pi and power it up; after ~10 minutes open http://k40.local:8040"
