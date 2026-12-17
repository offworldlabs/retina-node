# Standalone Deployment

Run the retina passive radar stack without Mender infrastructure (for advanced users and devs).

This is useful for a fast dev/testing loop without using Mender deployment infrastructure to test changes to services running on the node. Or if you plan on running the retina-stack on your own hardware and don't want to opt in to Mender.

[Owl-os](https://github.com/offworldlabs/owl-os) can be used as a base OS image (recommended - saves installing system requirements) or any Linux system (not all tested but should work in theory).

If you want a managed node as part of the retina-network, this approach is not recommended.

Uses a .env file to override paths and image versions in the shared docker-compose.yml for local use.

## Prerequisites

- Linux system (x86_64 or ARM64)
- Docker & Docker Compose
- SDRplay RSPduo with drivers installed
- SDRplay API library at `/usr/local/lib/libsdrplay_api.so.3.15`

## System requirements (if not using owl-os), install:

TODO: Document system requirements for non-owl-os systems

> [!WARNING]
> **If running on owl-os with Mender-deployed services**, stop them first:
> ```bash
> cd /data/mender-docker-compose/current/manifests
> sudo docker compose -p retina-node down
> ```
> To switch back to Mender-deployed services later:
> ```bash
> cd /opt/retina-standalone
> sudo docker compose down
> cd /data/mender-docker-compose/current/manifests
> sudo docker compose -p retina-node up -d
> ```

## Quick Start

```bash
# Clone the repo
sudo git clone https://github.com/offworldlabs/retina-node.git /opt/retina-standalone
# Or clone a specific release
sudo git clone -b v0.3.5 https://github.com/offworldlabs/retina-node.git /opt/retina-standalone
cd /opt/retina-standalone

# Set up config
sudo cp .env.example .env # Copy exampe .env
sudo cp config/default.yml config/config.yml # create a local config from defaults

# Edit your config
sudo nano config/config.yml  # Set location, frequency, etc.
sudo nano .env               # Set location for tar1090 map

# Start
sudo docker compose up -d
```

## Web Interfaces

Reach these on the host you are running the stack on: `localhost` when you are
sitting at it, otherwise its IP or hostname.

| Service | URL | Description |
|---------|-----|-------------|
| blah2 | http://\<host\>:49152/ | Passive radar display |
| tar1090 | http://\<host\>:8078/ | ADS-B aircraft map |
| adsb2dd | http://\<host\>:49155/ | Delay-Doppler truth overlay |

On owl-os the node also answers to its own `ret<node_id>.local`, and to the
shared `owl.local` that every node on the network answers. On any other Linux
host neither name exists, so use the host's address.

Note: retina-gui is not fully supported when running standalone (yet), config is not editable via the GUI and should be done manually.

## Development Workflow

For testing container changes without Mender:

1. **Build container images** (in the subcomponent repo, e.g. `blah2-arm`) - pushes to GHCR:
   - **Tagged release**: Push `v0.3.0` or `v0.3.0-rc1` tag - auto builds
   - **Dev testing**: Manual dispatch from Actions tab with `dev` tag (can re-run multiple times)

2. **Update `.env`** with the new image version you want to test:
    ```
    cd /opt/retina-standalone

    sudo nano .env  
    ```
   ```bash
   BLAH2_V=dev
   # or a specific version
   BLAH2_V=v0.3.0
   ```

3. **Stop, pull and restart**:
   ```bash
   sudo docker compose down
   sudo docker compose pull
   sudo docker compose up -d
   ```

4. **Check status, versions and logs**:
   ```bash
   sudo docker ps
   sudo docker logs -f blah2
   ```

## Configuration

Config is split between two files: `.env` for tar1090 and docker compose settings, and `config.yml` for blah2 settings. For standalone this should be editied manually.

### `.env` - Environment Settings

```bash
# Standalone mode (required)
SKIP_CONFIG_MERGER=true # We ignore this container as it is for fleet config management
CONFIG_DIR=./config
DATA_DIR=./data

# Not on owl-os: keeps Docker from creating /etc/mender (see below)
MENDER_CONF_DIR=./data/mender-conf

# ADSB Location (should match config/config.yml)
RECEIVER_LAT=37.7644
RECEIVER_LON=-122.3954
RECEIVER_ALT=23

# ADS-B settings
ADSBLOL_ENABLED=true
ADSBLOL_RADIUS=40

# External ADS-B feed (uncomment if you have a local source)
# READSB_NET_CONNECTOR=192.168.1.100,30005,beast_in

# Image versions (uncomment to override)
# BLAH2_V=dev
# TAR1090_V=v0.2.0
# ADSB2DD_V=v0.1.3
```

For development, uncomment and edit the image versions in `.env` to quickly switch between versions without modifying docker-compose.yml.

`MENDER_CONF_DIR` is where the stack looks for Mender's own configuration.
On owl-os that is `/etc/mender`, which is the default, and retina-telemetry
reads the installed OS release from it. On any other machine there is no such
directory: left at the default, Docker on Linux creates an empty, root-owned
`/etc/mender`, and Docker Desktop on macOS refuses the mount, so
retina-telemetry does not start. `.env.example` sets it to a directory under
`./data` for that reason. Remove the line only on owl-os.

### `config/config.yml` - blah2 Settings

Edit `config/config.yml` to set your location, frequency, and SDR settings. See [blah2-arm documentation](https://github.com/offworldlabs/blah2-arm) for full config options, and its [config/README.md](https://github.com/offworldlabs/blah2-arm/blob/main/config/README.md) for what each `process` setting does.

## Commands

From the install location (`/opt/retina-standalone`):

```bash
# Start all services
sudo docker compose up -d

# Stop all services
sudo docker compose down

# View logs
sudo docker logs blah2 --tail 50
sudo docker logs tar1090 --tail 50

# Restart after config change
sudo docker compose restart blah2

# Update to latest images
sudo docker compose pull
sudo docker compose up -d
```

## Updating

```bash
# Pull latest
sudo git pull
sudo docker compose pull
sudo docker compose up -d

# Or update to a specific release
sudo git fetch --tags
sudo git checkout v0.4.0
sudo docker compose pull
sudo docker compose up -d
```
