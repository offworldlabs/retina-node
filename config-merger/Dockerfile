FROM python:3.11-slim

# Install dependencies
RUN pip install --no-cache-dir pyyaml mergedeep

# Developer build only: the record-once IQ saver runs from this same image under
# a second tag (see the iq-recorder service). Its reader needs numpy.
RUN pip install --no-cache-dir numpy
COPY iq-recorder/iq_recorder.py iq-recorder/blah2_iq.py tools/drone-dev/cpi_cases.py tools/drone-dev/run_cpi_case.sh /opt/iq-recorder/

# Copy merge script
COPY config-merger/script/merge_config.py /usr/local/bin/merge_config.py
RUN chmod +x /usr/local/bin/merge_config.py

# Create config directories
RUN mkdir -p /config/defaults

# Copy default and forced configs (baked in)
COPY config/default.yml /config/defaults/default.yml
COPY config/forced.yml /config/defaults/forced.yml

# The script will be run via docker-compose command
WORKDIR /config

# Default command (can be overridden in docker-compose)
# Args: <defaults_dir> <user_config> <output_config>
CMD ["python3", "/usr/local/bin/merge_config.py", "/config/defaults", "/data/retina-node/config/user.yml", "/data/retina-node/config/config.yml"]
