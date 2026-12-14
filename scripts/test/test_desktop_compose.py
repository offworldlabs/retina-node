#!/usr/bin/env python3
"""
Tests for docker-compose.desktop.yml, the override that runs the Pi stack on a
desktop computer.

The test renders the real compose files with `docker compose config`, which
needs the docker CLI but no daemon. The environment holds the uncommented lines
of desktop.env.example and, apart from PATH and HOME, nothing else.
"""

import json
import os
import shutil
import subprocess
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SDRPLAY_LIB = '/usr/local/lib/libsdrplay_api.so.3'


class TestDesktopCompose(unittest.TestCase):

    def render(self, *files):
        self.assertIsNotNone(shutil.which('docker'), 'docker CLI not found on PATH; it renders the compose files')
        # COMPOSE_DISABLE_ENV_FILE keeps a local .env in the repo out of the render.
        env = {'PATH': os.environ['PATH'], 'HOME': os.environ['HOME'],
               'DOCKER_HOST': 'unix:///nonexistent', 'COMPOSE_DISABLE_ENV_FILE': '1'}
        with open(os.path.join(REPO, 'desktop.env.example')) as f:
            env.update(line.rstrip('\n').split('=', 1) for line in f if '=' in line and not line.startswith('#'))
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
        tag = services['config-merger']['image'].rsplit(':', 1)[1]
        for name in ('node-identity', 'mender-auth'):
            self.assertEqual(services[name]['image'].rsplit(':', 1)[1], tag, name)
        gui = services['retina-gui']
        self.assertEqual(gui['environment']['RETINA_PLATFORM'], 'desktop')
        self.assertIn(('bind', '/Users/you/.retina-node', '/Users/you/.retina-node'),
                      [(v['type'], v['source'], v['target']) for v in gui['volumes']])


if __name__ == '__main__':
    unittest.main()
