#!/usr/bin/env python3
"""
Tests for docker-compose.desktop.yml, the override that runs the Pi stack on a
desktop computer.

The test renders the real compose files with `docker compose config`, which
needs the docker CLI but no daemon. The environment holds the uncommented lines
of desktop.env.example and, apart from PATH and HOME, nothing else.

The image check, scripts/check_desktop_images.sh, runs against a stand-in
docker CLI that reports each image's platforms as a registry would.
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SDRPLAY_LIB = '/usr/local/lib/libsdrplay_api.so.3'
# `compose ... config --images` prints the image list; `manifest inspect
# --verbose <image>` prints the saved output for that image.
FAKE_DOCKER = '''#!/bin/sh
dir=$(dirname "$0")
if [ "$1" = compose ]; then cat "$dir/images"; else for ref; do :; done; cat "$dir/$(basename "$ref")"; fi
'''


class TestDesktopCompose(unittest.TestCase):

    def render(self, *files, **extra_env):
        self.assertIsNotNone(shutil.which('docker'), 'docker CLI not found on PATH; it renders the compose files')
        # COMPOSE_DISABLE_ENV_FILE keeps a local .env in the repo out of the render.
        env = {'PATH': os.environ['PATH'], 'HOME': os.environ['HOME'],
               'DOCKER_HOST': 'unix:///nonexistent', 'COMPOSE_DISABLE_ENV_FILE': '1'}
        with open(os.path.join(REPO, 'desktop.env.example')) as f:
            env.update(line.rstrip('\n').split('=', 1) for line in f if '=' in line and not line.startswith('#'))
        env.update(extra_env)
        args = [arg for name in files for arg in ('-f', name)]
        result = subprocess.run(['docker', 'compose', *args, '--profile', 'spectrum', 'config', '--format', 'json'],
                                cwd=REPO, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)['services']

    def test_desktop_override_runs_the_pi_stack_without_the_host_sdrplay_lib(self):
        pi = self.render('docker-compose.yml')
        services = self.render('docker-compose.yml', 'docker-compose.desktop.yml')

        self.assertIn(('/usr/local/lib/libsdrplay_api.so.3.15', SDRPLAY_LIB),
                      [(v['source'], v['target']) for v in pi['blah2']['volumes']])
        for name in ('blah2', 'retina-spectrum'):
            self.assertNotIn(SDRPLAY_LIB, [v['target'] for v in services[name]['volumes']], name)
            self.assertEqual(services[name]['volumes'], [v for v in pi[name]['volumes'] if v['target'] != SDRPLAY_LIB], name)
        self.assertIn('sdrplay-api', services['blah2']['depends_on'])
        self.assertEqual(services['sdrplay-api']['image'], services['blah2']['image'])
        gui = services['retina-gui']
        self.assertEqual(gui['environment']['RETINA_PLATFORM'], 'desktop')
        self.assertIn(('bind', '/Users/you/.retina-node', '/Users/you/.retina-node'),
                      [(v['type'], v['source'], v['target']) for v in gui['volumes']])

    def test_desktop_override_takes_the_node_identity_from_the_telemetry_directory(self):
        files = ('docker-compose.yml', 'docker-compose.desktop.yml')
        pi = self.render('docker-compose.yml')
        services = self.render(*files, RETINA_MACHINE_ID='ab' * 32, RETINA_DESKTOP_VERSION='0.2.0')
        unset = self.render(*files)['retina-telemetry']['environment']

        # Compose refuses a depends_on that names a service the files do not have.
        self.assertEqual(set(services) - set(pi), {'sdrplay-api', 'retina-gui'})
        for name, service in services.items():
            for volume in service.get('volumes', []):
                self.assertNotEqual(volume['target'], '/data/mender', name)
                self.assertFalse(volume['source'].endswith('/mender'), name)
        telemetry, merger = services['retina-telemetry'], services['config-merger']
        self.assertNotIn('depends_on', telemetry)
        self.assertEqual(telemetry['volumes'],
                         [v for v in pi['retina-telemetry']['volumes'] if not v['target'].endswith('/mender')])
        self.assertLessEqual({'RETINA_PLATFORM': 'desktop', 'RETINA_MACHINE_ID': 'ab' * 32,
                              'DEVICE_TYPE': 'desktop-macos-arm64', 'RETINA_DESKTOP_VERSION': '0.2.0',
                              'RETINA_API_URL': 'https://api.retina.fm/v1',
                              'DISK_PATH': '/data/retina-telemetry'}.items(), telemetry['environment'].items())
        self.assertEqual((unset['RETINA_MACHINE_ID'], unset['RETINA_DESKTOP_VERSION']), ('', ''))
        self.assertEqual(merger['environment']['NODE_ID_FILE'], '/data/retina-telemetry/node_id')
        self.assertEqual(services['retina-gui']['environment']['NODE_ID_FILE'],
                         '/Users/you/.retina-node/retina-telemetry/node_id')
        self.assertEqual(merger['volumes'][:2], pi['config-merger']['volumes'][:2])
        self.assertIn(('/data/retina-telemetry', True),
                      [(v['target'], v.get('read_only')) for v in merger['volumes']])

    def test_desktop_override_listens_on_loopback_only(self):
        services = self.render('docker-compose.yml', 'docker-compose.desktop.yml')

        for name in ('blah2_web', 'blah2_host', 'tar1090'):
            self.assertTrue(services[name].get('ports'), name)
        for name, service in services.items():
            for port in service.get('ports', []):
                self.assertEqual(port.get('host_ip'), '127.0.0.1', name)
        self.assertEqual(services['adsb2dd']['environment']['HOST'], '127.0.0.1')
        self.assertEqual(services['adsb2dd']['environment']['NODE_OPTIONS'], '--dns-result-order=ipv4first')
        self.assertEqual(services['blah2_api']['environment']['BLAH2_API_HOST'], '127.0.0.1')
        self.assertEqual(services['blah2_api']['environment']['BLAH2_INGEST_HOST'], '127.0.0.1')
        self.assertEqual(services['retina-spectrum']['environment']['RETINA_SPECTRUM_HOST'], '127.0.0.1')

    def test_desktop_override_passes_the_capture_source_to_blah2_and_sdrplay_api(self):
        pi = self.render('docker-compose.yml')
        files = ('docker-compose.yml', 'docker-compose.desktop.yml')
        network = self.render(*files, BLAH2_CAPTURE_TYPE='Network', BLAH2_CAPTURE_LISTEN='true')
        unset = self.render(*files)

        self.assertNotIn('BLAH2_CAPTURE_TYPE', pi['blah2']['environment'])
        for name in ('blah2', 'sdrplay-api'):
            self.assertEqual(network[name]['environment']['BLAH2_CAPTURE_TYPE'], 'Network', name)
            self.assertEqual(unset[name]['environment']['BLAH2_CAPTURE_TYPE'], '', name)
        self.assertEqual(network['blah2']['environment']['BLAH2_CAPTURE_LISTEN'], 'true')
        self.assertEqual(unset['blah2']['environment']['BLAH2_CAPTURE_LISTEN'], '')


class TestDesktopImageCheck(unittest.TestCase):

    def check(self, images):
        """Run the image check where each image's index lists the given platforms."""
        with tempfile.TemporaryDirectory() as fake:
            with open(os.path.join(fake, 'docker'), 'w') as f:
                f.write(FAKE_DOCKER)
            os.chmod(os.path.join(fake, 'docker'), 0o700)
            with open(os.path.join(fake, 'images'), 'w') as f:
                f.write('\n'.join(images) + '\n')
            for image, platforms in images.items():
                with open(os.path.join(fake, os.path.basename(image)), 'w') as f:
                    json.dump([{'Descriptor': {'platform': dict(zip(('os', 'architecture'), p.split('/')))}}
                               for p in platforms], f)
            env = dict(os.environ, PATH=fake + os.pathsep + os.environ['PATH'])
            return subprocess.run([os.path.join(REPO, 'scripts', 'check_desktop_images.sh'),
                                   'release.yaml', 'desktop.yaml', 'desktop.env'],
                                  env=env, capture_output=True, text=True)

    def test_desktop_images_pass_only_when_every_one_is_built_for_amd64_and_arm64(self):
        multi_arch = ['linux/amd64', 'linux/arm64', 'unknown/unknown']
        result = self.check({'ghcr.io/offworldlabs/retina-telemetry:v0.5.0': multi_arch,
                             'ghcr.io/offworldlabs/retina-spectrum:v0.1.2': ['linux/arm64', 'unknown/unknown']})
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('ghcr.io/offworldlabs/retina-spectrum:v0.1.2: index with linux/arm64\n', result.stdout)

        result = self.check({'ghcr.io/offworldlabs/retina-telemetry:v0.5.0': multi_arch,
                             'ghcr.io/offworldlabs/retina-spectrum:v0.1.2': multi_arch})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
