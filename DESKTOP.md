# Desktop install

Run a retina node on a desktop computer (macOS, Windows or a Linux desktop) with Docker.

The stack is the one a Pi runs: `docker-compose.yml` and the same images. A second file, `docker-compose.desktop.yml`, is laid over it as a compose override. It adds the pieces a Pi gets from its operating system (the SDRplay API service and the web GUI) and drops the host SDRplay library mount. A desktop node gets its id when you [link it](#link-the-node). The RETINA Node desktop app normally does everything below. This page describes what the app sets up and how to run the stack by hand on Linux.

For a Pi or any Linux board with the SDRplay library installed on the host, see [README.md](README.md) and [STANDALONE.md](STANDALONE.md).

## Installed layout

Everything lives under one directory, `<root>`. The default is `~/.retina-node`. The path must be absolute and must not contain spaces.

```
<root>/
  desktop.env
  retina-node/
    config/                  user.yml and the merged config.yml
    blah2/save, blah2/test   blah2 captures
    retina-tracker/output    tracker output
  retina-gui/                GUI state
  retina-telemetry/          node id, its token and the status
  mender-docker-compose/
    current/manifests/
      docker-compose.yaml            release file, same as the Pi
      docker-compose.override.yaml   the desktop override
      .env                           written by config-merger
```

`config/user.yml` is created from the defaults on the first run if it is missing. The setup wizard in retina-gui fills it in.

## desktop.env

`desktop.env.example` lists every setting with a reason for each. The paths above, the device type and the published ports come from this file. It is plain `KEY=VALUE` lines with absolute paths: no `export`, no quotes and no `$`.

Every compose call for the node loads it as process environment:

```bash
set -a; . <root>/desktop.env; set +a
```

It is not copied into `manifests/.env`. config-merger rewrites that file on every run. A compose call without `desktop.env` loaded stops with a "load desktop.env into the environment" message.

`DEVICE_TYPE` must match `desktop-(macos|linux|windows)-(arm64|amd64)`.

`RETINA_MACHINE_ID` says which computer this is. The app writes it again at every start, and `RETINA_DESKTOP_VERSION` with it.

## Run it by hand on Linux

Needs Docker Engine with Docker Compose 2.24.4 or later (`docker compose version`). The override uses `!override`, which that version introduced: [Compose startup](https://docs.docker.com/desktop/features/vmm/performance-checks/compose-startup/) says "The !override marker needs Compose 2.24.4 or later". Older versions accept the file but ignore `!override`, so blah2 keeps the host library mount; check `docker compose version` first.

Each release publishes three assets on its GitHub release: `retina-node-<version>-docker-compose.yaml`, `retina-node-<version>-docker-compose.desktop.yaml` and `retina-node-<version>-desktop.env.example`. Use the same version for all three. A release carries the desktop assets only when every image in the stack is multi-arch (amd64 and arm64) and public; the app skips a release without them.

```bash
VERSION=vX.Y.Z.W   # a retina-node release that publishes the desktop assets
ROOT="$HOME/.retina-node"
BASE="https://github.com/offworldlabs/retina-node/releases/download/$VERSION"
MANIFESTS="$ROOT/mender-docker-compose/current/manifests"

mkdir -p "$MANIFESTS" "$ROOT/retina-node/config" "$ROOT/retina-gui" "$ROOT/retina-telemetry"
curl -fL -o "$MANIFESTS/docker-compose.yaml" "$BASE/retina-node-$VERSION-docker-compose.yaml"
curl -fL -o "$MANIFESTS/docker-compose.override.yaml" "$BASE/retina-node-$VERSION-docker-compose.desktop.yaml"
curl -fL -o "$ROOT/desktop.env" "$BASE/retina-node-$VERSION-desktop.env.example"

# Put the real root in the paths and set the device type (desktop-linux-amd64 or desktop-linux-arm64).
sed -i.bak -e "s|/Users/you/.retina-node|$ROOT|g" -e "s|^DEVICE_TYPE=.*|DEVICE_TYPE=desktop-linux-amd64|" "$ROOT/desktop.env"
rm "$ROOT/desktop.env.bak"
chmod 600 "$ROOT/desktop.env"

# Say which computer this is. Run this again after the folder moves to another computer.
test -s /etc/machine-id &&
  MACHINE_ID=$(printf 'retina-desktop-machine:v1:%s' "$(tr -d '\n' < /etc/machine-id)" | sha256sum | cut -d' ' -f1) &&
  sed -i "s|^RETINA_MACHINE_ID=.*|RETINA_MACHINE_ID=$MACHINE_ID|" "$ROOT/desktop.env"

set -a; . "$ROOT/desktop.env"; set +a
cd "$MENDER_COMPOSE_DIR/current/manifests"
docker compose -p retina-node pull
docker compose -p retina-node up -d
```

Then open `http://localhost:8079` for the setup wizard. If `/etc/machine-id` is missing or empty, `RETINA_MACHINE_ID` stays empty: the node runs but cannot be linked.

Compose runs in the manifests directory with `-p retina-node` and no `-f`, so it picks up `docker-compose.yaml` and `docker-compose.override.yaml` by name. Run the `set -a` and `cd` lines again in any new shell before the commands below.

```bash
docker compose -p retina-node ps
docker compose -p retina-node logs -f blah2 sdrplay-api
docker compose -p retina-node down
```

Linux Docker Engine runs host networking natively. The user needs access to `/var/run/docker.sock`, which retina-gui mounts.

## Link the node

A new node has no id and sends nothing. In the setup at `http://localhost:8079` you get a code. Sign in at [retina.fm/link](https://retina.fm/link) and type the code there. When the setup is finished, the server gives the node its id. A new node is on probation until an administrator approves it.

The server gets the machine id, a hash, so it can tell that two computers are two nodes:

- If you copy the data folder to another computer, run the "Say which computer this is" step of [Run it by hand on Linux](#run-it-by-hand-on-linux) there before you start the node. The copy then sends nothing and asks to be linked, and the first computer carries on. The RETINA Node app does this step itself at every start.
- If the step isn't run, or you clone a whole virtual machine with its machine id, both run as one node. The server notices within a few minutes and stops both, and each asks to be linked again.
- A cloned virtual machine needs a new `/etc/machine-id` before that step, and `docker compose -p retina-node up -d` after it. On systemd systems, this gives it a new one: `sudo rm -f /etc/machine-id /var/lib/dbus/machine-id && sudo systemd-machine-id-setup`.
- If you reinstall and keep the folder, there is nothing to do.
- If you wipe the folder, link again with the same account. The website offers you the same node.

After a node is unlinked, the setup shows "Link again".

## Ports

The compose file uses host networking for most services, so their ports are fixed and cannot be remapped. The rest are published ports, set in `desktop.env`.

| Service | Pi | Desktop | Set by |
|---------|----|---------|--------|
| retina-gui | 80 (host app, not in the compose file) | 8079 | `RETINA_GUI_PORT` |
| blah2 web | 49152 | 49152 | `BLAH2_WEB_PORT` |
| blah2 host | 8080 | 8077 | `BLAH2_HOST_PORT` |
| tar1090 | 8078 | 8078 | `TAR1090_PORT` |
| adsb2dd | 49155 | 49155 | fixed |
| retina-spectrum | 3020 | 3020 | fixed, only with the `spectrum` profile |
| blah2, blah2-api | 3000, 3001, 3002, 4000-4003 | same | fixed |
| retina-tracker | 30100, 30101 (loopback only) | same | fixed |
| radio bridge | not used | 30120 (macOS and Windows only: the Mac or Windows loopback, or the WSL switch address with Docker Engine in WSL 2) | `BLAH2_CAPTURE_PORT` |

Port 49152 stays because the radar controller card in retina-gui links to it. Port 8078 stays because blah2 reads ADS-B truth from `localhost:8078` (`truth.adsb.tar1090` in `config/default.yml`). The blah2 host port moved off 8080, which is a common development server port, and nothing links to it. If another program already uses one of these ports, the matching container cannot start.

On desktop, every URL is `http://localhost:<port>`.

Every port listens on 127.0.0.1 only, so only this computer can open them. Other devices on the network cannot. The override sets:

| Setting | Value |
|---------|-------|
| published ports (blah2 web, blah2 host, tar1090) | bound to `127.0.0.1` |
| blah2-api `BLAH2_API_HOST` | `127.0.0.1` |
| blah2-api `BLAH2_INGEST_HOST` | `127.0.0.1` |
| adsb2dd `HOST` | `127.0.0.1` |
| adsb2dd `NODE_OPTIONS` | `--dns-result-order=ipv4first` |
| retina-spectrum `RETINA_SPECTRUM_HOST` | `127.0.0.1` |

The blah2-api listens on loopback only, not on `172.17.0.1`: on native Linux that docker0 gateway is an address of the host that the network can route to. So blah2 host's `/api` proxy is not served on desktop; use port 3000 instead. adsb2dd gets `--dns-result-order=ipv4first` because Node 18 resolves `localhost` to `::1` first, which tar1090 does not listen on.

## Docker Desktop

macOS and Windows run Docker inside Docker Desktop's VM. What the stack needs from it:

- Docker Desktop 4.34 or later. Host networking is supported from 4.34 ([host network driver](https://docs.docker.com/engine/network/drivers/host/): "Host networking is supported on Docker Desktop version 4.34 and later"), and 4.27.2 is the first release that bundles Compose 2.24.5 ([release notes](https://docs.docker.com/desktop/release-notes/)). Version 4.34 requires signing in to Docker to use host networking; the 4.35.0 notes say "The host networking feature no longer requires users to be signed-in in order to use it."
- Host networking turned on: Settings > Resources > Network > Enable host networking, then Apply and restart. It does not work with Enhanced Container Isolation, and only Linux containers are supported.
- The data root under a shared directory. On macOS `/Users` is shared by default, so the default `~/.retina-node` works. A root elsewhere has to be added under Resources > File sharing, or Docker reports "Mounts denied". On Windows the app writes the data root in the form the VM sees, see [Windows](#windows).
- The Docker socket. retina-gui mounts `/var/run/docker.sock`, which Docker Desktop provides inside its VM, and runs compose through it. It also mounts the data root at the same path as on the host, because the Docker daemon reads every bind mount source in the compose files as a host path.

## SDRplay API

The blah2 image and the retina-spectrum image carry the SDRplay API 3.15.2 library and service, taken from blah2-arm's vendored `lib/sdrplay-3.15.2`. The `sdrplay-api` container runs that service. The desktop app ships none of it, and nothing from SDRplay is installed on the host.

A host that already runs SDRplay's own service (the [STANDALONE.md](STANDALONE.md) setup) should stop it before the desktop stack starts, since the container runs its own. See [Radio on Linux](#radio-on-linux).

## Radio on macOS

Docker Desktop's VM cannot see the RSPduo, so on a Mac the radio is read on the host and blah2 gets its samples over TCP.

- Install the SDRplay API from SDRplay's page, <https://www.sdrplay.com/api/>. You accept SDRplay's licence there. The desktop app does not install it.
- The app runs `retina-sdr-bridge` on the Mac. It listens on `127.0.0.1:30120` and streams the RSPduo samples.
- The app writes `BLAH2_CAPTURE_TYPE=Network` to `desktop.env`. blah2 then uses its Network capture source and connects to `BLAH2_CAPTURE_HOST` and `BLAH2_CAPTURE_PORT`, which default to `127.0.0.1` and `30120`. With host networking on Docker Desktop that is the Mac's loopback.
- `sdrplay-api` logs one line and idles, since the SDRplay API service you installed runs on the Mac for the bridge, not in the container.
- The `spectrum` profile needs the RSPduo on USB inside the VM, so it is not available on macOS.

## Windows

Windows x64 runs the same stack on either of two engines. The app uses Docker Desktop when it is installed and set up, and Docker Engine inside WSL 2 otherwise. The radio works as on a Mac: the app runs `retina-sdr-bridge` on Windows and blah2 reads the samples over TCP.

| | Docker Desktop | Docker Engine in WSL 2 |
|---|---|---|
| Data root in `desktop.env` | `/run/desktop/mnt/host/c/Users/you/.retina-node`, the same folder as `C:\Users\you\.retina-node` seen from the VM | `/home/you/.retina-node`, in the home of the distro's default user (`/root/.retina-node` if that user is root) |
| Where the files are | on the Windows drive | in the distro's Linux file system, `\\wsl.localhost\<distro>\home\you\.retina-node` from Windows |
| How compose runs | through Docker Desktop | as root through `wsl.exe`, inside the distro |
| Who listens for the radio stream | blah2, on `127.0.0.1:30120`; the bridge connects to it | the bridge, on the Windows address on the WSL switch, which is the distro's default gateway; on `127.0.0.1:30120` with mirrored networking. blah2 connects to it |
| `BLAH2_CAPTURE_HOST` | `127.0.0.1`: with host networking on, the containers share the PC's loopback | the same address the bridge listens on, written again at every start |
| `BLAH2_CAPTURE_LISTEN` | `true` | `false` |

- Every path key in `desktop.env` is a path the engine sees, never a `C:\` path. `DEVICE_TYPE` is `desktop-windows-amd64` and `BLAH2_CAPTURE_TYPE` is `Network`. The root must not contain spaces.
- The distro must be a WSL 2 distro with Docker Engine and the Compose plugin (2.24.4 or later) in it, and systemd on (`[boot] systemd=true` in `/etc/wsl.conf`) or the `docker` init script. Docker Desktop's own `docker-desktop` distros do not count. The app keeps one `wsl.exe` session open while it runs the node, since WSL ends an idle distro. So the engine runs while the app runs: an app update keeps it running, and after a restart the app starts it again when it opens at sign-in. Quitting the app stops the node within half a minute.
- With Docker Desktop the node does not depend on the app, only its radio does. After a restart, the app starts Docker Desktop when it opens at sign-in, Docker brings the containers back, and the app starts the bridge once they run.
- On Docker Desktop blah2 listens because the other way round is too slow. The radio is 16 MB/s, and a connection that a container opens to Windows costs so much CPU that a 2-core PC lost about half of it. When the bridge connects to the container, nothing is lost.
- Install the SDRplay API on Windows from SDRplay's page, <https://www.sdrplay.com/api/>, as on a Mac.
- Containers in the distro cannot reach `127.0.0.1` on Windows under NAT networking, so the bridge listens on the WSL switch address. Windows Firewall can block inbound connections on that address, and then blah2 never reaches the bridge. The app shows "Allow access". When you click it, Windows asks once for administrator rights and the app adds one inbound rule called "RETINA Node radio bridge": TCP port 30120 only, from the local subnet only. The app never adds it by itself, and the node does not start while access is blocked. Mirrored networking and Docker Desktop need no rule.
- The app never installs WSL, a distro, Docker Engine, Docker Desktop or the SDRplay API. To set up the WSL engine, run `wsl --install -d Ubuntu`, then install Docker Engine as in [Docker's Ubuntu guide](https://docs.docker.com/engine/install/ubuntu/).
- The `spectrum` profile needs the RSPduo on USB inside the engine, so it is not available on Windows.

## Radio on Linux

Docker Engine on Linux reaches the RSPduo directly: there is no bridge, and nothing from SDRplay is installed on the host.

- Use Docker Engine, not Docker Desktop for Linux. Desktop runs the containers in a VM, which cannot see the RSPduo's USB device. `docker info --format '{{.OperatingSystem}}'` prints `Docker Desktop` under it.
- The user must be in the `docker` group (`sudo usermod -aG docker "$USER"`, then log in again), because the app and `docker compose` run as that user and talk to `/var/run/docker.sock`.
- No SDRplay API and no udev rule on the host. `sdrplay-api` and blah2 are privileged and bind `/dev/bus/usb`, the whole directory, so they open the RSPduo as root. The service runs from the blah2 image.
- A host-installed SDRplay API service competes with the container for the device, `/dev/shm` and the pid namespace. SDRplay's Linux installer registers it as the systemd unit `sdrplay`, or as the init script `/etc/init.d/sdrplayService` where `/etc/systemd/system` does not exist. Before the stack starts, stop it and keep it from starting at boot: `sudo systemctl disable --now sdrplay` for the unit, `sudo service sdrplayService stop && sudo update-rc.d sdrplayService disable` for the init script. The app warns while either one is set to start at boot and shows the command.
- The app writes `BLAH2_CAPTURE_TYPE=RspDuo` and `DEVICE_TYPE=desktop-linux-amd64` (on x86_64) to `desktop.env`, and no `BLAH2_CAPTURE_HOST` or `BLAH2_CAPTURE_PORT`. Run by hand, leave `BLAH2_CAPTURE_TYPE` unset or empty: blah2 then uses the capture type in `config.yml`, `RspDuo` by default.
- Until an RSPduo is on USB, `sdrplay-api` and blah2 log `no RSPduo found on USB (vendor 1df7), waiting` and the rest of the stack runs.

## USB

A Mac and Windows read the RSPduo through the bridge on the host. Where an engine's VM cannot see it, `sdrplay-api` and blah2 log `no RSPduo found on USB (vendor 1df7), waiting` and keep waiting, and the rest of the stack runs.

On Linux with Docker Engine, `sdrplay-api` and blah2 get the same USB, `/dev/shm` and pid mounts as on a Pi. This is not yet proven with an RSPduo.

## Updates

A node updates to a newer release with the same three assets from that release tag. The app fetches them and applies them. By hand, download the two compose files again into the manifests directory, compare the new `desktop.env.example` with your `desktop.env` for added keys, then run `pull` and `up -d` as above.

A node set up by hand before linking needs two more steps. Add `RETINA_MACHINE_ID=` and `RETINA_DESKTOP_VERSION=` to `desktop.env` and fill the first as in [Run it by hand on Linux](#run-it-by-hand-on-linux). Then load `desktop.env` again and run `up -d --remove-orphans` once, which removes the old `node-identity` container. The old `mender` folder is not used any more.

## Release checklist

Before tagging a retina-node release that carries the desktop assets:

- Make the GHCR package `retina-gui` public after its first push. The gate reads images anonymously, so a private package fails it.
- Run the retina-gui image build (workflow dispatch) before the first retina-node tag that carries desktop assets, so the `RETINA_GUI_V` image exists.
- Point `BLAH2_V` and `SPECTRUM_V` at the first tags that carry the SDRplay files in blah2 and the listen-address settings (`BLAH2_API_HOST`, `RETINA_SPECTRUM_HOST`). Older tags ignore those settings and listen on every interface.
- The `BLAH2_V` tag must also know `BLAH2_CAPTURE_LISTEN`. With an older one on Docker Desktop for Windows, blah2 and the radio bridge both try to connect and the radio stays silent.
- The `TELEMETRY_V` and `RETINA_GUI_V` tags must also know linking. With older ones a desktop node cannot get an id.
- The desktop assets appear only once every image lists linux/amd64 and linux/arm64. `scripts/check_desktop_images.sh` checks this. To run it before tagging:

```bash
scripts/check_desktop_images.sh docker-compose.yml docker-compose.desktop.yml desktop.env.example
```
