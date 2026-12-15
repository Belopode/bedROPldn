# Running `bedROPldn` on a Debian 13 VM with an RTL8188EU USB Adapter

Step-by-step guide for getting an RTL8188EU USB Wi-Fi adapter (tested with **TP-Link TL-WN725N v3**) working with `bedROPldn` inside a Debian 13 (Trixie, Linux 6.12+) QEMU/KVM VM using the patched [`adokitkat/rtl8188eus`](https://github.com/adokitkat/rtl8188eus) driver.

---

## 1. VM & USB Passthrough Setup

1. Create/boot a **Debian 13** VM (tested on `6.12.121+deb13-amd64`) with:
   - Wired virtual NIC (e.g. `enp1s0`) for SSH / internet access
   - **USB passthrough** of your RTL8188EU Wi-Fi dongle to the VM
2. Inside the VM, verify the USB adapter is visible:
   ```bash
   lsusb
   ```

---

## 2. Install Build & Wireless Dependencies

```bash
sudo apt update
sudo apt install -y \
  git build-essential dkms bc \
  linux-headers-$(uname -r) \
  iw aircrack-ng python3 python3-venv python3-pip
```

---

## 3. Blacklist the In-Kernel `rtl8xxxu` Driver

Debian's built-in `rtl8xxxu` driver binds to RTL8188EU adapters by default, but its monitor mode filters out other-BSS frames on this chipset, so passive capture for LDN does not work. Blacklist it so `8188eu` owns the adapter:

```bash
echo "blacklist rtl8xxxu" | sudo tee /etc/modprobe.d/blacklist-rtl8xxxu.conf
sudo modprobe -r rtl8xxxu 2>/dev/null || true
```

---

## 4. Build & Install the Patched `8188eu` Driver (DKMS)

The [`adokitkat/rtl8188eus`](https://github.com/adokitkat/rtl8188eus) fork includes fixes for Linux 5.12+/5.15+/6.12+ (netdev `dev_addr` warnings, monitor VIF add/delete deadlock, Debian 6.12.y `set_monitor_channel` header detection, and multi-monitor VIF RX/TX + `active monitor` support required by `kinnay/LDN`).

```bash
cd ~
git clone https://github.com/adokitkat/rtl8188eus.git
cd rtl8188eus

# Clean any previous DKMS install before installing
sudo dkms remove 8188eu/5.3.9 --all 2>/dev/null || true
sudo rm -rf /usr/src/8188eu-5.3.9

# Run with bash (dkms-install.sh uses bash syntax)
sudo bash dkms-install.sh
```

Load the newly installed module:

```bash
sudo modprobe -r 8188eu 2>/dev/null || true
sudo modprobe 8188eu
```

---

## 5. Verify the Driver & Capabilities

1. Confirm `8188eu` (not `rtl8xxxu`) is bound to the adapter:
   ```bash
   lsmod | grep -E "8188eu|rtl8xxxu"
   sudo iw dev
   ```
   Note your **phy name** (e.g. `phy0`) and **interface name** (e.g. `wlx0cef1547cf91`).

2. Confirm `active monitor` is advertised (replace `phy0` with your phy):
   ```bash
   sudo iw phy phy0 info | grep -i "active monitor"
   ```
   Expected output:
   ```text
   Device supports active monitor (which will ACK incoming frames)
   ```

3. *(Optional)* Verify two-interface monitor setup + RX/TX injection:
   ```bash
   sudo nmcli device set <iface> managed no
   sudo ip link set <iface> down

   sudo iw phy phy0 interface add ldn type monitor flags otherbss
   sudo ip link set ldn up
   sudo iw dev ldn set channel 6
   sudo iw phy phy0 interface add ldn-ack type monitor flags otherbss active
   sudo ip link set ldn-ack up

   # Optional injection test against a nearby AP on channel 6
   sudo aireplay-ng --ignore-negative-one -9 -e "<AP_SSID>" -a <AP_BSSID> ldn

   # Clean up test interfaces
   sudo iw dev ldn-ack del
   sudo iw dev ldn del
   ```

---

## 6. Stop NetworkManager & `wpa_supplicant` Before Hosting

Even if you mark the primary interface (`<iface>`) as unmanaged, `NetworkManager` and `wpa_supplicant` can still react to the newly created `ldn` / `ldn-ack` / `ldn-tap` interfaces and cause Switch LDN errors (`2203-0065` / `2203-0039`).

> **Note:** Stopping `NetworkManager` usually drops SSH on `enp1s0`, so run this from the **VM console** and restart `NetworkManager` afterward (`sudo systemctl start NetworkManager`).

```bash
sudo systemctl stop NetworkManager wpa_supplicant
sudo ip link set <iface> down
```

Replace `<iface>` with your adapter's interface name from `sudo iw dev` (for example `wlx0cef1547cf91`). Leave `<iface>` **down** when starting `main.py`.

---

## 7. Install & Run `bedROPldn`

1. Clone `bedROPldn` and install Python dependencies:
   ```bash
   cd ~
   git clone https://github.com/Belopode/bedROPldn.git
   cd bedROPldn
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

2. Copy your Switch 1 `prod.keys` into `switch/prod.keys`.

3. Check your current `phy` name right before starting (it can change after reloading the module or replugging USB):
   ```bash
   sudo iw dev
   ```

4. Start `bedROPldn` (replace `<friend_nsa_id>` and `phy0` as needed):
   ```bash
   sudo -E .venv/bin/python main.py --nsa-id <friend_nsa_id> --phy phy0 --channel 6
   ```

5. On your Nintendo Switch, open **Minecraft**, press **Y** → **Local Wireless** → **Play**, and join the LDN world.

---

## Troubleshooting

- **`No such file or directory (-2)` for `phy0`:** Reloading `8188eu` or replugging the dongle increments the phy index. Run `sudo iw dev` and pass the current `phyN` to `--phy`.
- **`Device or resource busy (-16)` when setting channel:** Ensure the primary interface (`<iface>`) is unmanaged and **down** (`sudo ip link set <iface> down`), and no stale `ldn` / `ldn-ack` interfaces remain (`sudo iw dev`).
- **Stale build after pulling driver updates:** Always remove `/usr/src/8188eu-5.3.9` before re-running `sudo bash dkms-install.sh`, otherwise `cp -r` nests the new directory inside the old one:
  ```bash
  sudo dkms remove 8188eu/5.3.9 --all
  sudo rm -rf /usr/src/8188eu-5.3.9
  sudo bash dkms-install.sh
  ```
- **Check kernel logs if anything misbehaves:**
  ```bash
  sudo dmesg | grep -E "WARNING|cut here|BUG|Oops|8188eu|rtl8xxxu"
  ```
