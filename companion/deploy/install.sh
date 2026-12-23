#!/usr/bin/env bash
# Install the companion on the Raspberry Pi (run from the companion/ folder).
set -euo pipefail
DEST=/opt/opendartboard-companion
sudo apt-get install -y python3 qrencode
sudo mkdir -p "$DEST" /etc/opendartboard-companion
sudo cp -r odb_companion web "$DEST"/
if [ ! -f /etc/opendartboard-companion/config.json ]; then
  sudo cp config.example.json /etc/opendartboard-companion/config.json
  echo "-> Edit /etc/opendartboard-companion/config.json (WLED host, board name)"
fi
sudo cp deploy/opendartboard-companion.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now opendartboard-companion
sleep 2
systemctl --no-pager status opendartboard-companion | head -5
echo "Open http://$(hostname -I | awk '{print $1}'):8080/print.html to print the QR code"
