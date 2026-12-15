# bedROPldn

> [!NOTE]
> If needed, you can use [`LocalVersionMatch`](https://github.com/Belopode/LocalVersionMatch) to update  Minecraft to the recommended version (1.26.62).

Host a Minecraft Server hosting the [`bedROP`](https://github.com/falsidge/bedROP) exploit over Nintendo Switch / Switch 2 local wireless (**LDN**).

On first run, `main.py` automatically downloads and configures the official Linux Bedrock Dedicated Server in `server/` and copies the world (and any bundled packs) from `save/` into it.

## Requirements

- **Linux** with **Python 3.12+** (required by [`ldn`](https://github.com/kinnay/LDN))
- **Wi-Fi adapter** supporting monitor mode + frame injection (e.g. MediaTek `mt7921e`/`mt76`, or Realtek `RTL8188EU` such as TP-Link TL-WN725N v3 — see [Debian VM + RTL8188EU guide](DEBIAN_VM_RTL8188EU.md). Intel Wi-Fi chips aren't supported)
- **Switch 1 `prod.keys`** (put in: `switch/prod.keys`)
- **A friend's NSA ID** (You need a logged Nintendo Account on your Switch with AT LEAST one friend already cached on it)

## Setup

Install Python dependencies:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

If NetworkManager manages your Wi-Fi card, stop it before hosting (and restart it afterwards):

```bash
sudo systemctl stop NetworkManager
```

### Getting a Friend's NSA ID

```bash
# Log in with the same on-console Nintendo Account
npx nxapi@next nso auth
npx nxapi@next nso friends
```

Copy any friend's 16-character hex value from the **`NSA ID`** column. (friend needs to be cached on Switch)

## Usage

```bash
sudo -E .venv/bin/python main.py --nsa-id <friend_nsa_id> --phy phy0
```

Common options:

```bash
# Switch 1 (protocol 1) on channel 11 with a custom world name
sudo -E .venv/bin/python main.py --nsa-id 0123456789abcdef --phy phy0 --protocol 1 --channel 11 --world "My World"

# Use the latest Linux BDS release instead of the default 1.26.62.1
sudo -E .venv/bin/python main.py --nsa-id 0123456789abcdef --bds-version latest

# Attach to an already-running Bedrock server instead of auto-launching BDS
sudo -E .venv/bin/python main.py --nsa-id 0123456789abcdef --no-server --port 19132
```

On your Switch, open **Minecraft**, press **Y**, select **Local Wireless**, then go to **Play**. Tap the LDN world to join. (download resource pack when joining)

After joining, quit world to install bedROP.
