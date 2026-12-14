"""
Tests for retina-node-identity, the desktop node's identity and Mender
identity script. Each test runs the real script under /bin/sh against a
temporary identity dir.
"""

import os
import re
import stat
import subprocess

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'retina-node-identity')


def run_identity(identity_dir, device_type='desktop-linux-arm64'):
    env = dict(os.environ, RETINA_IDENTITY_DIR=str(identity_dir), DEVICE_TYPE=device_type)
    return subprocess.run(['/bin/sh', SCRIPT], env=env, capture_output=True, text=True)


def test_generates_a_node_id_once_and_returns_it_on_every_later_run(tmp_path):
    first = run_identity(tmp_path)
    second = run_identity(tmp_path)

    assert first.returncode == 0, first.stderr
    assert re.fullmatch(r'node_id=ret[0-9a-f]{8}\ndevice_type=desktop-linux-arm64\n', first.stdout)
    assert second.returncode == 0, second.stderr
    assert second.stdout == first.stdout
    node_id = first.stdout.splitlines()[0].removeprefix('node_id=')
    assert (tmp_path / 'node_id').read_text() == node_id + '\n'
    assert stat.S_IMODE((tmp_path / 'node_id').stat().st_mode) == 0o600
    assert (tmp_path / 'device_type').read_text() == 'device_type=desktop-linux-arm64\n'


def test_keeps_an_existing_node_id(tmp_path):
    (tmp_path / 'node_id').write_text('ret00000000\n')

    result = run_identity(tmp_path, 'desktop-windows-amd64')

    assert result.returncode == 0, result.stderr
    assert result.stdout == 'node_id=ret00000000\ndevice_type=desktop-windows-amd64\n'
    assert (tmp_path / 'node_id').read_text() == 'ret00000000\n'


def test_rejects_a_device_type_that_is_not_a_desktop_type(tmp_path):
    result = run_identity(tmp_path, 'pi5-v3-arm64')

    assert result.returncode == 1
    assert result.stdout == ''
    assert 'DEVICE_TYPE' in result.stderr
    assert os.listdir(tmp_path) == []
