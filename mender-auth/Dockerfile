# Mender auth daemon for a desktop RETINA node, plus the node's identity
# script. Built with this directory as the context.
FROM debian:bookworm-slim

# Follows mender_client_version in owl-os versions.yml.
ARG MENDER_AUTH_VERSION=5.1.0-1+debian+bookworm

COPY mender-io-archive-keyring.gpg /usr/share/keyrings/mender-io-archive-keyring.gpg

RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates; \
    echo 'deb [signed-by=/usr/share/keyrings/mender-io-archive-keyring.gpg] https://downloads.mender.io/repos/device-components debian/bookworm/stable main' \
        > /etc/apt/sources.list.d/mender.list; \
    apt-get update; \
    apt-get install -y --no-install-recommends "mender-auth=${MENDER_AUTH_VERSION}" dbus jq; \
    rm -rf /var/lib/apt/lists/*

# Mender state (device key) lives on the data volume, as on the Pi. The
# system bus runs without a machine id, so the image carries none.
RUN rm -rf /var/lib/mender /var/lib/dbus/machine-id \
    && mkdir -p /data/mender /etc/mender /usr/share/mender/identity \
    && ln -s /data/mender /var/lib/mender

COPY --chmod=0755 retina-node-identity run-mender-auth /usr/local/bin/
RUN ln -sf /usr/local/bin/retina-node-identity /usr/share/mender/identity/mender-device-identity

CMD ["run-mender-auth"]
