#!/bin/sh
# Runs on the Pi, from a git clone of this repo in ~/k40: libusb, uv, USB permissions, and a systemd service.
set -e
cd "$HOME/k40"
sudo apt-get update -q && sudo apt-get install -y -q libusb-1.0-0 git python3-tk  # K40 Whisperer imports tkinter
[ -x "$HOME/.local/bin/uv" ] || curl -LsSf https://astral.sh/uv/install.sh | sh
"$HOME/.local/bin/uv" sync --frozen

# Laser USB (1a86:5512) readable by the plugdev group, which the default Pi user is in.
echo 'SUBSYSTEM=="usb", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5512", MODE="0664", GROUP="plugdev"' \
  | sudo tee /etc/udev/rules.d/97-k40-laser.rules >/dev/null
sudo udevadm control --reload-rules && sudo udevadm trigger
sudo usermod -a -G plugdev "$USER"

sudo tee /etc/systemd/system/k40-laser.service >/dev/null <<UNIT
[Unit]
Description=K40 laser web UI
Wants=network-online.target
After=network-online.target

[Service]
User=$USER
WorkingDirectory=$HOME/k40
Environment=HOST=0.0.0.0 PYTHONUNBUFFERED=1
ExecStart=$HOME/.local/bin/uv run --frozen laser_web/server.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable k40-laser
sudo systemctl restart k40-laser
echo "K40 web UI: http://$(hostname).local:8040"
