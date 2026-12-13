# Raspberry Pi deployment

- The app runs on a Raspberry Pi 3 at `pi@k40.local` (SSH key login, passwordless sudo), served on the LAN at http://k40.local:8040 by the systemd unit `k40-laser`.
- The Pi runs a git clone of `main` in `~/k40`. The UI's **Update from GitHub** button (`/api/update`) pulls `main`, runs `uv sync` and restarts, so changes reach the Pi only once they are pushed.
- Fresh SD cards are made with `pi/write-card.sh` (macOS, cloud-init). The first boot clones from GitHub, so push before booting a new card.
- Python is uv-managed (`python-preference = "only-managed"` in `pyproject.toml`): K40 Whisperer imports tkinter, which distro Pythons often lack. Don't switch back to the system Python.
- Logs: `ssh pi@k40.local journalctl -u k40-laser -f`. First-boot log: `/var/log/cloud-init-output.log`.
