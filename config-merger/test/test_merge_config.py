#!/usr/bin/env python3
"""
Tests for merge_config.py in retina-node config-merger

Adapted from blah2-arm tests for the simplified 3-argument version.
"""

import os
import shutil
import tempfile
import unittest

import yaml


class TestConfigMerge(unittest.TestCase):

    def setUp(self):
        """Create temporary directories for each test"""
        self.test_dir = tempfile.mkdtemp()
        self.defaults_dir = os.path.join(self.test_dir, 'defaults')
        self.config_dir = os.path.join(self.test_dir, 'config')
        os.makedirs(self.defaults_dir)
        os.makedirs(self.config_dir)

    def tearDown(self):
        """Clean up temporary directories"""
        shutil.rmtree(self.test_dir)

    def write_yaml(self, path, data):
        """Helper to write YAML file"""
        with open(path, 'w') as f:
            yaml.dump(data, f)

    def read_yaml(self, path):
        """Helper to read YAML file"""
        with open(path) as f:
            return yaml.safe_load(f)

    def run_merge(self):
        """Run the merge script"""
        import subprocess

        # Find merge_config.py relative to test file
        test_dir = os.path.dirname(__file__)                    # config-merger/test/
        merger_dir = os.path.dirname(test_dir)                  # config-merger/
        script_path = os.path.join(merger_dir, 'script', 'merge_config.py')

        user_yml = os.path.join(self.config_dir, 'user.yml')
        output_yml = os.path.join(self.config_dir, 'config.yml')

        # Note: Only 3 arguments (removed debug_yml parameter)
        result = subprocess.run([
            'python3', script_path,
            self.defaults_dir, user_yml, output_yml
        ], capture_output=True, text=True)

        if result.returncode != 0:
            print(f"STDOUT: {result.stdout}")
            print(f"STDERR: {result.stderr}")

        self.assertEqual(result.returncode, 0, f"Merge script failed: {result.stderr}")

        return output_yml

    def test_config_yml_is_replaced_not_rewritten(self):
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), {'network': {'ip': '0.0.0.0'}})
        output = self.run_merge()
        before = os.stat(output).st_ino
        self.run_merge()
        self.assertNotEqual(os.stat(output).st_ino, before)
        self.assertEqual(self.read_yaml(output)['network']['ip'], '0.0.0.0')

    def test_dev_build_iq_cache_reaches_blah2_and_user_can_switch_it_off(self):
        """The drone dev build ships process.iqCache on. A node's user.yml does
        not mention it, so the merged config must carry it from the real
        defaults, and a user.yml override must be able to turn it off again."""
        repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        for name in ('default.yml', 'forced.yml'):
            shutil.copy(os.path.join(repo, 'config', name), self.defaults_dir)
        user = os.path.join(self.config_dir, 'user.yml')
        self.write_yaml(user, {'process': {'data': {'cpi': 0.5}, 'detection': {'minDelay': 1, 'nCentroid': 3}}})
        merged = self.read_yaml(self.run_merge())
        self.assertEqual(merged['process']['iqCache'], {'enable': True, 'nCpi': 48})
        self.assertEqual(merged['process']['detection']['minDelay'], 1)
        self.assertEqual(merged['process']['data']['cpi'], 0.5)

        self.write_yaml(user, {'process': {'iqCache': {'enable': False}}})
        merged = self.read_yaml(self.run_merge())
        self.assertFalse(merged['process']['iqCache']['enable'])

    def test_defaults_only(self):
        """Test merge with only default.yml"""
        default_config = {
            'process': {'detection': {'pfa': 0.001}},
            'network': {'ip': '0.0.0.0'}
        }
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})

        output_yml = self.run_merge()

        # user.yml should be created
        user_yml = os.path.join(self.config_dir, 'user.yml')
        self.assertTrue(os.path.exists(user_yml))

        # Output should match defaults
        output = self.read_yaml(output_yml)
        self.assertEqual(output['process']['detection']['pfa'], 0.001)
        self.assertEqual(output['network']['ip'], '0.0.0.0')

    def test_user_override(self):
        """Test that user.yml overrides defaults"""
        default_config = {
            'process': {'detection': {'pfa': 0.001, 'minDelay': 5}},
            'network': {'ip': '0.0.0.0'}
        }
        user_config = {
            'process': {'detection': {'pfa': 0.0001}}  # Override pfa only
        }

        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})
        self.write_yaml(os.path.join(self.config_dir, 'user.yml'), user_config)

        output_yml = self.run_merge()
        output = self.read_yaml(output_yml)

        # User override should apply
        self.assertEqual(output['process']['detection']['pfa'], 0.0001)
        # Other defaults should remain
        self.assertEqual(output['process']['detection']['minDelay'], 5)
        self.assertEqual(output['network']['ip'], '0.0.0.0')

    def test_forced_override(self):
        """Test that forced.yml overrides everything"""
        default_config = {
            'process': {'detection': {'pfa': 0.001}},
            'network': {'ip': '0.0.0.0'}
        }
        user_config = {
            'process': {'detection': {'pfa': 0.0001}}
        }
        forced_config = {
            'process': {'detection': {'pfa': 0.00001}}  # Force different value
        }

        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), forced_config)
        self.write_yaml(os.path.join(self.config_dir, 'user.yml'), user_config)

        output_yml = self.run_merge()
        output = self.read_yaml(output_yml)

        # Forced should override user
        self.assertEqual(output['process']['detection']['pfa'], 0.00001)

    def test_deep_merge(self):
        """Test deep merging of nested dictionaries"""
        default_config = {
            'location': {
                'rx': {'latitude': 0, 'longitude': 0, 'altitude': 0},
                'tx': {'latitude': 0, 'longitude': 0, 'altitude': 0}
            }
        }
        user_config = {
            'location': {
                'rx': {'latitude': 37.7749}  # Only override latitude
            }
        }

        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})
        self.write_yaml(os.path.join(self.config_dir, 'user.yml'), user_config)

        output_yml = self.run_merge()
        output = self.read_yaml(output_yml)

        # Deep merge should preserve other values
        self.assertEqual(output['location']['rx']['latitude'], 37.7749)
        self.assertEqual(output['location']['rx']['longitude'], 0)
        self.assertEqual(output['location']['rx']['altitude'], 0)
        self.assertIn('tx', output['location'])

    def test_empty_user_config(self):
        """Test with empty user.yml"""
        default_config = {'process': {'detection': {'pfa': 0.001}}}

        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})
        self.write_yaml(os.path.join(self.config_dir, 'user.yml'), {})

        output_yml = self.run_merge()
        output = self.read_yaml(output_yml)

        # Should just use defaults
        self.assertEqual(output['process']['detection']['pfa'], 0.001)

    def test_missing_forced_config(self):
        """Test that missing forced.yml doesn't break merge"""
        default_config = {'process': {'detection': {'pfa': 0.001}}}

        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        # Don't create forced.yml

        output_yml = self.run_merge()
        output = self.read_yaml(output_yml)

        # Should still work with just defaults
        self.assertEqual(output['process']['detection']['pfa'], 0.001)

    def test_list_replacement_not_merge(self):
        """Test that lists are replaced, not merged"""
        default_config = {
            'list_items': [1, 2, 3],
            'other': 'value'
        }
        user_config = {
            'list_items': [4, 5]
        }

        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})
        self.write_yaml(os.path.join(self.config_dir, 'user.yml'), user_config)

        output_yml = self.run_merge()
        output = self.read_yaml(output_yml)

        # List should be replaced, not merged
        self.assertEqual(output['list_items'], [4, 5])

    def test_tar1090_env_generated(self):
        """Test that tar1090.env is generated when tar1090 config exists"""
        default_config = {
            'process': {'detection': {'pfa': 0.001}},
            'tar1090': {
                'adsblol_fallback': True,
                'adsblol_radius': 50,
                'location': {
                    'latitude': -34.9192,
                    'longitude': 138.6027,
                    'altitude': 110
                }
            }
        }
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})

        self.run_merge()

        # Check tar1090.env was created
        env_path = os.path.join(self.config_dir, 'tar1090.env')
        self.assertTrue(os.path.exists(env_path), "tar1090.env should be generated")

        # Read and verify contents
        with open(env_path) as f:
            env_content = f.read()

        self.assertIn('RECEIVER_LAT=-34.9192', env_content)
        self.assertIn('RECEIVER_LON=138.6027', env_content)
        self.assertIn('RECEIVER_ALT=110', env_content)
        self.assertIn('ADSBLOL_ENABLED=true', env_content)
        self.assertIn('ADSBLOL_RADIUS=50', env_content)

    def test_tar1090_env_not_generated_without_config(self):
        """Test that tar1090.env is not generated when tar1090 config is missing"""
        default_config = {
            'process': {'detection': {'pfa': 0.001}},
            'network': {'ip': '0.0.0.0'}
        }
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})

        self.run_merge()

        # Check tar1090.env was NOT created
        env_path = os.path.join(self.config_dir, 'tar1090.env')
        self.assertFalse(os.path.exists(env_path), "tar1090.env should not be generated without tar1090 config")

    def test_tar1090_env_adsblol_disabled(self):
        """Test that ADSBLOL_ENABLED is false when adsblol_fallback is false"""
        default_config = {
            'tar1090': {
                'adsblol_fallback': False,
                'adsblol_radius': 40,
                'location': {
                    'latitude': 0,
                    'longitude': 0,
                    'altitude': 0
                }
            }
        }
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})

        self.run_merge()

        env_path = os.path.join(self.config_dir, 'tar1090.env')
        with open(env_path) as f:
            env_content = f.read()

        self.assertIn('ADSBLOL_ENABLED=false', env_content)

    def test_tar1090_env_omits_an_unset_location(self):
        """This used to write RECEIVER_LAT=0, which is Null Island: a real
        place the node then claimed to be."""
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), {
            'tar1090': {'adsblol_fallback': True, 'adsblol_radius': 40},
            'location': {'rx': {'latitude': None, 'longitude': None,
                                'altitude': None, 'name': None}},
        })
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})

        self.run_merge()

        with open(os.path.join(self.config_dir, 'tar1090.env')) as f:
            env_content = f.read()

        self.assertNotIn('RECEIVER_LAT=', env_content)
        # The adsb.lol query is a radius around the receiver. With no receiver
        # there is no query to make, only a wrong one feeding blah2 false truth.
        self.assertIn('ADSBLOL_ENABLED=false', env_content)

    def test_tar1090_env_partial_location_is_not_sited(self):
        """A latitude with no longitude is not a position."""
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), {
            'tar1090': {'adsblol_fallback': True, 'adsblol_radius': 40},
            'location': {'rx': {'latitude': 42.241528, 'longitude': None}},
        })
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})

        self.run_merge()

        with open(os.path.join(self.config_dir, 'tar1090.env')) as f:
            env_content = f.read()

        self.assertNotIn('RECEIVER_LAT=', env_content)
        self.assertIn('ADSBLOL_ENABLED=false', env_content)

    def test_tar1090_env_returns_once_the_owner_sets_a_location(self):
        """The unset case must not be sticky."""
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), {
            'tar1090': {'adsblol_fallback': True, 'adsblol_radius': 40},
            'location': {'rx': {'latitude': None, 'longitude': None, 'altitude': None}},
        })
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})
        self.write_yaml(os.path.join(self.config_dir, 'user.yml'), {
            'location': {'rx': {'latitude': 42.241528, 'longitude': -72.648361,
                                'altitude': 619.2, 'name': 'ret4c844c20'}}
        })

        self.run_merge()

        with open(os.path.join(self.config_dir, 'tar1090.env')) as f:
            env_content = f.read()

        self.assertIn('RECEIVER_LAT=42.241528', env_content)
        self.assertIn('ADSBLOL_ENABLED=true', env_content)

    def test_tar1090_env_zero_is_a_real_location(self):
        """0,0 set by an owner is a choice, not an absence."""
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), {
            'tar1090': {'adsblol_fallback': True, 'adsblol_radius': 40},
            'location': {'rx': {'latitude': 0, 'longitude': 0, 'altitude': 0}},
        })
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})

        self.run_merge()

        with open(os.path.join(self.config_dir, 'tar1090.env')) as f:
            env_content = f.read()

        self.assertIn('RECEIVER_LAT=0', env_content)
        self.assertIn('ADSBLOL_ENABLED=true', env_content)

    def test_tar1090_env_user_override(self):
        """Test that user config overrides tar1090 settings in .env"""
        default_config = {
            'tar1090': {
                'adsblol_fallback': True,
                'adsblol_radius': 40,
                'location': {
                    'latitude': 0,
                    'longitude': 0,
                    'altitude': 0
                }
            }
        }
        user_config = {
            'tar1090': {
                'adsblol_radius': 100,
                'location': {
                    'latitude': 51.5074
                }
            }
        }
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})
        self.write_yaml(os.path.join(self.config_dir, 'user.yml'), user_config)

        self.run_merge()

        env_path = os.path.join(self.config_dir, 'tar1090.env')
        with open(env_path) as f:
            env_content = f.read()

        # User overrides should apply
        self.assertIn('RECEIVER_LAT=51.5074', env_content)
        self.assertIn('ADSBLOL_RADIUS=100', env_content)
        # Defaults should remain for non-overridden values
        self.assertIn('RECEIVER_LON=0', env_content)

    def test_legacy_scalar_gain_reduction_migrated(self):
        """Test that a legacy scalar gainReduction from user.yml is migrated to a per-tuner pair"""
        default_config = {
            'capture': {'device': {'gainReduction': [40, 40]}}
        }
        user_config = {
            'capture': {'device': {'gainReduction': 30}}  # legacy scalar override
        }

        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})
        self.write_yaml(os.path.join(self.config_dir, 'user.yml'), user_config)

        output_yml = self.run_merge()
        output = self.read_yaml(output_yml)

        self.assertEqual(output['capture']['device']['gainReduction'], [30, 30])

    def test_actual_config_files(self):
        """Test merge with actual config files from retina-node repo"""
        import subprocess

        # Use actual config files from repo
        merger_dir = os.path.dirname(os.path.dirname(__file__))  # config-merger/
        repo_root = os.path.dirname(merger_dir)                   # retina-node/
        actual_defaults_dir = os.path.join(repo_root, 'config')

        # Verify config files exist
        default_yml_path = os.path.join(actual_defaults_dir, 'default.yml')
        if not os.path.exists(default_yml_path):
            self.skipTest(f"Actual config file not found: {default_yml_path}")

        # Create test user.yml
        user_yml = os.path.join(self.config_dir, 'user.yml')
        user_config = {'network': {'node_id': 'test-node'}}
        self.write_yaml(user_yml, user_config)

        output_yml = os.path.join(self.config_dir, 'config.yml')

        # Run merge with actual config files
        script_path = os.path.join(merger_dir, 'script', 'merge_config.py')
        result = subprocess.run([
            'python3', script_path,
            actual_defaults_dir, user_yml, output_yml
        ], capture_output=True, text=True)

        if result.returncode != 0:
            print(f"STDOUT: {result.stdout}")
            print(f"STDERR: {result.stderr}")

        self.assertEqual(result.returncode, 0, "Merge with actual configs failed")

        # Verify output is valid YAML and has expected structure
        output = self.read_yaml(output_yml)
        self.assertIn('process', output)
        self.assertIn('network', output)
        self.assertEqual(output['network']['node_id'], 'test-node')

        # Verify retina-tracker.yaml was generated
        tracker_yaml_path = os.path.join(self.config_dir, 'retina-tracker.yaml')
        self.assertTrue(os.path.exists(tracker_yaml_path),
                         "retina-tracker.yaml should be generated with actual config")

        # Verify tar1090.env was generated
        env_path = os.path.join(self.config_dir, 'tar1090.env')
        self.assertTrue(os.path.exists(env_path), "tar1090.env should be generated with actual config")

        with open(env_path) as f:
            env_content = f.read()

        # Read the expected values from default.yml rather than duplicating
        # them. This test's purpose is that the merger propagates the real
        # config into tar1090.env — not that the config holds any particular
        # site. Hardcoding them meant 64ff0c9, which deliberately replaced the
        # site-specific defaults with generic placeholders, silently broke this.
        defaults = self.read_yaml(default_yml_path)
        rx = defaults['location']['rx']
        tar1090 = defaults.get('tar1090', {})

        sited = rx.get('latitude') is not None and rx.get('longitude') is not None

        if sited:
            self.assertIn(f"RECEIVER_LAT={rx['latitude']}", env_content)
            self.assertIn(f"RECEIVER_LON={rx['longitude']}", env_content)
            self.assertIn(f"RECEIVER_ALT={rx['altitude']}", env_content)
        else:
            # The shipped default carries no location on purpose, so a node
            # nobody has configured must not name a position at all.
            self.assertNotIn("RECEIVER_LAT=", env_content)
            self.assertNotIn("RECEIVER_LON=", env_content)

        self.assertIn(
            f"ADSBLOL_ENABLED={'true' if tar1090.get('adsblol_fallback') and sited else 'false'}",
            env_content,
        )
        self.assertIn(f"ADSBLOL_RADIUS={tar1090['adsblol_radius']}", env_content)

    def test_tar1090_env_with_adsb_source(self):
        """Test that READSB_NET_CONNECTOR is included in .env when configured"""
        default_config = {
            'tar1090': {
                'adsb_source': '192.168.8.183,30005,beast_in',
                'adsblol_fallback': True,
                'adsblol_radius': 40,
                'location': {
                    'latitude': -34.9192,
                    'longitude': 138.6027,
                    'altitude': 110
                }
            }
        }
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})

        self.run_merge()

        # Check tar1090.env contains READSB_NET_CONNECTOR
        env_path = os.path.join(self.config_dir, 'tar1090.env')
        self.assertTrue(os.path.exists(env_path))

        with open(env_path) as f:
            env_content = f.read()

        self.assertIn('READSB_NET_CONNECTOR=192.168.8.183,30005,beast_in', env_content)

    def test_tar1090_env_without_adsb_source(self):
        """Test that READSB_NET_CONNECTOR is omitted when not configured (empty string)"""
        default_config = {
            'tar1090': {
                'adsb_source': '',  # Empty string - should not be included in .env
                'adsblol_fallback': True,
                'adsblol_radius': 40,
                'location': {
                    'latitude': -34.9192,
                    'longitude': 138.6027,
                    'altitude': 110
                }
            }
        }
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})

        self.run_merge()

        # Check tar1090.env does NOT contain READSB_NET_CONNECTOR
        env_path = os.path.join(self.config_dir, 'tar1090.env')
        self.assertTrue(os.path.exists(env_path))

        with open(env_path) as f:
            env_content = f.read()

        self.assertNotIn('READSB_NET_CONNECTOR', env_content)

    def test_tar1090_env_uses_location_rx(self):
        """Test that tar1090 uses location.rx for receiver position"""
        default_config = {
            'location': {
                'rx': {
                    'latitude': 37.7644,
                    'longitude': -122.3954,
                    'altitude': 23
                }
            },
            'tar1090': {
                'adsblol_fallback': True,
                'adsblol_radius': 40
            }
        }
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})

        self.run_merge()

        env_path = os.path.join(self.config_dir, 'tar1090.env')
        with open(env_path) as f:
            env_content = f.read()

        # Should use location.rx values
        self.assertIn('RECEIVER_LAT=37.7644', env_content)
        self.assertIn('RECEIVER_LON=-122.3954', env_content)
        self.assertIn('RECEIVER_ALT=23', env_content)

    def tracker_yaml(self):
        """retina-tracker.yaml as the tracker itself would load it.

        Mirrors retina_tracker.config.load_config() (v0.5.0): it updates each of
        its own sections from the file's, so a null section or a null file raises
        there and the tracker crash-loops. Asserting through this catches that
        here instead of on a node.
        """
        loaded = self.read_yaml(os.path.join(self.config_dir, 'retina-tracker.yaml'))
        tracker_defaults = {'tracker': {'m_threshold': 3, 'gate_threshold': 9.0}}
        for key in tracker_defaults:
            if key in loaded:
                tracker_defaults[key].update(loaded[key])
        return loaded

    def test_retina_tracker_yaml_generated(self):
        """retina-tracker.yaml carries the retina_tracker section as `tracker`"""
        default_config = {
            'process': {'detection': {'pfa': 0.001}},
            'retina_tracker': {'gate_threshold': 12.0},
        }
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})

        self.run_merge()

        self.assertEqual(self.tracker_yaml(), {'tracker': {'gate_threshold': 12.0}})

    def test_retina_tracker_yaml_empty_without_config(self):
        """With no retina_tracker section the file is still written, as {}"""
        default_config = {
            'process': {'detection': {'pfa': 0.001}},
            'network': {'ip': '0.0.0.0'},
        }
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})

        self.run_merge()

        self.assertEqual(self.tracker_yaml(), {})

    def test_retina_tracker_yaml_user_override(self):
        """user.yml overrides retina_tracker settings in retina-tracker.yaml"""
        default_config = {
            'retina_tracker': {'gate_threshold': 12.0},
        }
        user_config = {
            'retina_tracker': {'gate_threshold': 15.0},
        }
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), default_config)
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})
        self.write_yaml(os.path.join(self.config_dir, 'user.yml'), user_config)

        self.run_merge()

        self.assertEqual(self.tracker_yaml()['tracker']['gate_threshold'], 15.0)

    # --- min_snr removal ----------------------------------------------------
    # retina-tracker v0.5.0 reads no SNR threshold. Every node's user.yml still
    # holds the first-boot copy of it, so the merger drops it there.

    def write_min_snr_configs(self, user_tracker):
        """A default.yml without retina_tracker, as shipped, and a user.yml holding one."""
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'),
                        {'process': {'detection': {'pfa': 0.001}}})
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})
        self.write_yaml(os.path.join(self.config_dir, 'user.yml'),
                        {'process': {'detection': {'pfa': 0.001}}, 'retina_tracker': user_tracker})

    def test_min_snr_first_boot_copy_dropped(self):
        """The first-boot 7.0, or any value retina-gui wrote, is gone from both outputs"""
        for value in (7.0, 4.5):
            with self.subTest(min_snr=value):
                self.write_min_snr_configs({'min_snr': value})

                output = self.read_yaml(self.run_merge())

                self.assertNotIn('retina_tracker', output)
                self.assertEqual(self.tracker_yaml(), {})

    def test_min_snr_dropped_other_tracker_keys_kept(self):
        """Only min_snr goes; a real tracker override in the same section survives"""
        self.write_min_snr_configs({'min_snr': 4.5, 'gate_threshold': 12.0})

        output = self.read_yaml(self.run_merge())

        self.assertEqual(output['retina_tracker'], {'gate_threshold': 12.0})
        self.assertEqual(self.tracker_yaml(), {'tracker': {'gate_threshold': 12.0}})

    def test_empty_or_null_tracker_section_never_reaches_the_tracker_as_null(self):
        """An empty or null section is dropped, never written as `tracker: null`"""
        for section in ({}, None):
            with self.subTest(section=section):
                self.write_min_snr_configs(section)

                output = self.read_yaml(self.run_merge())

                self.assertNotIn('retina_tracker', output)
                self.assertEqual(self.tracker_yaml(), {})

    def test_stale_tracker_yaml_overwritten(self):
        """A file left by an earlier merge is replaced, not left saying min_snr"""
        self.write_min_snr_configs({'min_snr': 7.0})
        self.write_yaml(os.path.join(self.config_dir, 'retina-tracker.yaml'),
                        {'tracker': {'min_snr': 7.0}})

        self.run_merge()

        self.assertEqual(self.tracker_yaml(), {})

    def test_min_snr_migration_does_not_rewrite_user_yml(self):
        """user.yml on disk is untouched, so the migration stays load-bearing"""
        self.write_min_snr_configs({'min_snr': 7.0})
        user_path = os.path.join(self.config_dir, 'user.yml')
        with open(user_path) as f:
            before = f.read()

        self.run_merge()

        with open(user_path) as f:
            self.assertEqual(f.read(), before)

    def test_shipped_default_has_no_min_snr(self):
        """The repo's own default.yml no longer ships a retina_tracker section"""
        repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        with open(os.path.join(repo_root, 'config', 'default.yml')) as f:
            shipped = yaml.safe_load(f)
        self.assertNotIn('retina_tracker', shipped)


    # --- Doppler span migration -------------------------------------------
    # The span is fleet policy: every node runs default.yml's, whatever its
    # user.yml holds. forced.yml is the only overlay that can change it.

    def default_with_span(self, doppler_min=-1000, doppler_max=1000):
        """A default.yml carrying the shipped ambiguity block."""
        return {
            'process': {
                'ambiguity': {
                    'delayMin': -10,
                    'delayMax': 400,
                    'dopplerMin': doppler_min,
                    'dopplerMax': doppler_max,
                }
            }
        }

    def write_span_configs(self, user_ambiguity, forced_config=None):
        """Write a default/user/forced set differing only in the ambiguity block."""
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), self.default_with_span())
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), forced_config or {})
        self.write_yaml(os.path.join(self.config_dir, 'user.yml'),
                        {'process': {'ambiguity': user_ambiguity}})

    def test_doppler_span_first_boot_copies_migrated(self):
        """Both spans default.yml has shipped give way to the current default"""
        for old in (200, 300):
            with self.subTest(span=old):
                self.write_span_configs({'delayMin': -5, 'delayMax': 350,
                                         'dopplerMin': -old, 'dopplerMax': old})

                output = self.read_yaml(self.run_merge())
                ambiguity = output['process']['ambiguity']

                self.assertEqual(ambiguity['dopplerMin'], -1000)
                self.assertEqual(ambiguity['dopplerMax'], 1000)
                # Only the Doppler bounds move; the rest of the block is the user's.
                self.assertEqual(ambiguity['delayMin'], -5)
                self.assertEqual(ambiguity['delayMax'], 350)

    def test_doppler_span_any_user_value_overridden(self):
        """No user.yml span survives: symmetric, asymmetric or half legacy"""
        for lo, hi in ((-500, 500), (-200, 1000), (-300, 400), (-2000, 2000)):
            with self.subTest(span=(lo, hi)):
                self.write_span_configs({'dopplerMin': lo, 'dopplerMax': hi})

                output = self.read_yaml(self.run_merge())

                self.assertEqual(output['process']['ambiguity']['dopplerMin'], -1000)
                self.assertEqual(output['process']['ambiguity']['dopplerMax'], 1000)

    def test_doppler_span_single_bound_dropped(self):
        """A user.yml setting only one bound cannot narrow the span either"""
        self.write_span_configs({'dopplerMax': 300})

        output = self.read_yaml(self.run_merge())

        self.assertEqual(output['process']['ambiguity']['dopplerMin'], -1000)
        self.assertEqual(output['process']['ambiguity']['dopplerMax'], 1000)

    def test_doppler_span_forced_still_wins(self):
        """forced.yml keeps the last word over the migrated span"""
        self.write_span_configs(
            {'dopplerMin': -300, 'dopplerMax': 300},
            forced_config={'process': {'ambiguity': {'dopplerMin': -250, 'dopplerMax': 250}}},
        )

        output = self.read_yaml(self.run_merge())

        self.assertEqual(output['process']['ambiguity']['dopplerMin'], -250)
        self.assertEqual(output['process']['ambiguity']['dopplerMax'], 250)

    def test_doppler_span_migration_does_not_rewrite_user_yml(self):
        """The overlay on disk is untouched, so the migration has to stay in place"""
        self.write_span_configs({'dopplerMin': -300, 'dopplerMax': 300})

        self.run_merge()

        user = self.read_yaml(os.path.join(self.config_dir, 'user.yml'))
        self.assertEqual(user['process']['ambiguity']['dopplerMin'], -300)
        self.assertEqual(user['process']['ambiguity']['dopplerMax'], 300)

    def test_doppler_span_absent_from_user_config(self):
        """A user.yml with no ambiguity block just takes the default"""
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), self.default_with_span())
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})
        self.write_yaml(os.path.join(self.config_dir, 'user.yml'),
                        {'network': {'node_id': 'test-node'}})

        output = self.read_yaml(self.run_merge())

        self.assertEqual(output['process']['ambiguity']['dopplerMin'], -1000)
        self.assertEqual(output['process']['ambiguity']['dopplerMax'], 1000)

    def test_shipped_default_is_fleet_span(self):
        """The real default.yml ships +/-1000 Hz, the span every node is moved to"""
        repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        with open(os.path.join(repo, 'config', 'default.yml')) as f:
            ambiguity = yaml.safe_load(f)['process']['ambiguity']

        self.assertEqual((ambiguity['dopplerMin'], ambiguity['dopplerMax']), (-1000, 1000))

    # --- tracker_forward migration ----------------------------------------
    # Same first-boot-copy problem as the Doppler span: every node persists the
    # block that shipped when it booted, so default.yml alone cannot move it.

    def default_with_forward(self, enabled=True, host='127.0.0.1', port=30100):
        """A default.yml carrying the shipped tracker_forward block."""
        return {
            'network': {
                'ip': '0.0.0.0',
                'ports': {'api': 3000},
                'tracker_forward': {'enabled': enabled, 'host': host, 'port': port},
            }
        }

    def write_forward_configs(self, user_network, forced_config=None):
        """Write a default/user/forced set differing only in the network block."""
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), self.default_with_forward())
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), forced_config or {})
        self.write_yaml(os.path.join(self.config_dir, 'user.yml'), {'network': user_network})

    def test_tracker_forward_first_boot_copy_migrated(self):
        """The block that shipped with gui-side forwarding gives way to the default"""
        self.write_forward_configs(
            {'node_id': 'test-node',
             'tracker_forward': {'enabled': False, 'host': 'blah2_tracker', 'port': 3012}})

        forward = self.read_yaml(self.run_merge())['network']['tracker_forward']

        self.assertTrue(forward['enabled'])
        self.assertEqual(forward['host'], '127.0.0.1')
        self.assertEqual(forward['port'], 30100)

    def test_tracker_forward_migration_leaves_the_rest_of_network_alone(self):
        """Only the forwarding block moves; everything else is still the user's"""
        self.write_forward_configs(
            {'node_id': 'ret7dd2cb0d', 'ip': '10.0.0.1',
             'tracker_forward': {'enabled': False, 'host': 'blah2_tracker', 'port': 3012}})

        network = self.read_yaml(self.run_merge())['network']

        self.assertEqual(network['node_id'], 'ret7dd2cb0d')
        self.assertEqual(network['ip'], '10.0.0.1')

    def test_tracker_forward_deliberate_target_kept(self):
        """A node aimed somewhere real is a choice, not a first-boot copy"""
        self.write_forward_configs(
            {'tracker_forward': {'enabled': True, 'host': '192.168.0.9', 'port': 9999}})

        forward = self.read_yaml(self.run_merge())['network']['tracker_forward']

        self.assertEqual(forward['host'], '192.168.0.9')
        self.assertEqual(forward['port'], 9999)

    def test_tracker_forward_deliberately_disabled_elsewhere_kept(self):
        """Disabled is only a fossil alongside the rest of the legacy triple"""
        self.write_forward_configs(
            {'tracker_forward': {'enabled': False, 'host': '127.0.0.1', 'port': 30100}})

        forward = self.read_yaml(self.run_merge())['network']['tracker_forward']

        self.assertFalse(forward['enabled'])

    def test_tracker_forward_partial_legacy_match_kept(self):
        """The legacy host on a different port is not the block we shipped"""
        self.write_forward_configs(
            {'tracker_forward': {'enabled': False, 'host': 'blah2_tracker', 'port': 3013}})

        forward = self.read_yaml(self.run_merge())['network']['tracker_forward']

        self.assertFalse(forward['enabled'])
        self.assertEqual(forward['port'], 3013)

    def test_tracker_forward_extra_key_is_not_the_shipped_block(self):
        """Anything added by hand makes it someone's config rather than a copy"""
        self.write_forward_configs(
            {'tracker_forward': {'enabled': False, 'host': 'blah2_tracker',
                                 'port': 3012, 'note': 'left off on purpose'}})

        forward = self.read_yaml(self.run_merge())['network']['tracker_forward']

        self.assertFalse(forward['enabled'])
        self.assertEqual(forward['note'], 'left off on purpose')

    def test_tracker_forward_forced_still_wins(self):
        """forced.yml keeps the last word over a migrated block"""
        self.write_forward_configs(
            {'tracker_forward': {'enabled': False, 'host': 'blah2_tracker', 'port': 3012}},
            forced_config={'network': {'tracker_forward': {'enabled': False}}},
        )

        forward = self.read_yaml(self.run_merge())['network']['tracker_forward']

        self.assertFalse(forward['enabled'])

    def test_tracker_forward_migration_does_not_rewrite_user_yml(self):
        """The overlay on disk is untouched, so the migration has to stay in place"""
        self.write_forward_configs(
            {'tracker_forward': {'enabled': False, 'host': 'blah2_tracker', 'port': 3012}})

        self.run_merge()

        user = self.read_yaml(os.path.join(self.config_dir, 'user.yml'))
        self.assertEqual(user['network']['tracker_forward'],
                         {'enabled': False, 'host': 'blah2_tracker', 'port': 3012})

    def test_tracker_forward_absent_from_user_config(self):
        """A user.yml with no forwarding block just takes the default"""
        self.write_forward_configs({'node_id': 'test-node'})

        forward = self.read_yaml(self.run_merge())['network']['tracker_forward']

        self.assertTrue(forward['enabled'])
        self.assertEqual(forward['port'], 30100)

    # --- ADS-B truth server migration -------------------------------------
    # Same first-boot-copy problem again: the shipped truth server persists in
    # every overlay, so default.yml alone cannot move a node off a dead host.

    def default_with_truth(self, tar1090='localhost:8078'):
        """A default.yml carrying the shipped ADS-B truth block."""
        return {
            'truth': {
                'adsb': {
                    'enabled': True,
                    'tar1090': tar1090,
                    'adsb2dd': 'localhost:49155',
                }
            }
        }

    def write_truth_configs(self, user_adsb, forced_config=None):
        """Write a default/user/forced set differing only in the truth block."""
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), self.default_with_truth())
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), forced_config or {})
        self.write_yaml(os.path.join(self.config_dir, 'user.yml'), {'truth': {'adsb': user_adsb}})

    def test_adsb_truth_first_boot_copy_migrated(self):
        """The remote host that shipped gives way to the node's own tar1090"""
        self.write_truth_configs({'enabled': True, 'tar1090': 'sfo1.retnode.com'})

        adsb = self.read_yaml(self.run_merge())['truth']['adsb']

        self.assertEqual(adsb['tar1090'], 'localhost:8078')

    def test_adsb_truth_migration_leaves_the_rest_of_adsb_alone(self):
        """Only the truth server moves; every other setting is still the user's"""
        self.write_truth_configs(
            {'enabled': True, 'tar1090': 'sfo1.retnode.com',
             'adsb2dd': 'localhost:49155', 'delay_tolerance': 4.5})

        adsb = self.read_yaml(self.run_merge())['truth']['adsb']

        self.assertEqual(adsb['tar1090'], 'localhost:8078')
        self.assertEqual(adsb['delay_tolerance'], 4.5)

    def test_adsb_truth_deliberate_server_kept(self):
        """A node aimed at some other host is a choice, not a first-boot copy"""
        self.write_truth_configs({'tar1090': 'adsb.example.internal:8080'})

        adsb = self.read_yaml(self.run_merge())['truth']['adsb']

        self.assertEqual(adsb['tar1090'], 'adsb.example.internal:8080')

    def test_adsb_truth_receiver_address_kept(self):
        """A receiver's own address is wrong differently, and not ours to rewrite"""
        self.write_truth_configs({'tar1090': '192.168.1.143:30005'})

        adsb = self.read_yaml(self.run_merge())['truth']['adsb']

        self.assertEqual(adsb['tar1090'], '192.168.1.143:30005')

    def test_adsb_truth_legacy_host_with_a_port_kept(self):
        """The legacy host named with a port is not the string we shipped"""
        self.write_truth_configs({'tar1090': 'sfo1.retnode.com:8078'})

        adsb = self.read_yaml(self.run_merge())['truth']['adsb']

        self.assertEqual(adsb['tar1090'], 'sfo1.retnode.com:8078')

    def test_adsb_truth_forced_still_wins(self):
        """forced.yml keeps the last word over a migrated truth server"""
        self.write_truth_configs(
            {'tar1090': 'sfo1.retnode.com'},
            forced_config={'truth': {'adsb': {'tar1090': 'forced.example:8078'}}},
        )

        adsb = self.read_yaml(self.run_merge())['truth']['adsb']

        self.assertEqual(adsb['tar1090'], 'forced.example:8078')

    def test_adsb_truth_migration_does_not_rewrite_user_yml(self):
        """The overlay on disk is untouched, so the migration has to stay in place"""
        self.write_truth_configs({'tar1090': 'sfo1.retnode.com'})

        self.run_merge()

        user = self.read_yaml(os.path.join(self.config_dir, 'user.yml'))
        self.assertEqual(user['truth']['adsb']['tar1090'], 'sfo1.retnode.com')

    def test_adsb_truth_absent_from_user_config(self):
        """A user.yml with no truth server just takes the default"""
        self.write_truth_configs({'enabled': True})

        adsb = self.read_yaml(self.run_merge())['truth']['adsb']

        self.assertEqual(adsb['tar1090'], 'localhost:8078')

    # --- blah2 tracker removal --------------------------------------------
    # The same first-boot-copy problem again, but unconditional: the code these
    # keys configured no longer exists, so there is no deliberate value to keep.

    def write_tracker_configs(self, user_process=None, user_ports=None,
                              forced_config=None):
        """Write a default/user/forced set where default.yml has no tracker."""
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), {
            'process': {'detection': {'enable': True}},
            'network': {'ip': '0.0.0.0', 'ports': {'api': 3000, 'map': 3001}},
        })
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), forced_config or {})
        user = {}
        if user_process is not None:
            user['process'] = user_process
        if user_ports is not None:
            user['network'] = {'ports': user_ports}
        self.write_yaml(os.path.join(self.config_dir, 'user.yml'), user)

    def test_tracker_block_removed_from_merged_config(self):
        """The first-boot copy of process.tracker does not survive the merge"""
        self.write_tracker_configs(user_process={
            'tracker': {'enable': True, 'initiate': {'M': 3, 'N': 5, 'maxAcc': 10},
                        'delete': 10, 'smooth': 'none'}})

        process = self.read_yaml(self.run_merge())['process']

        self.assertNotIn('tracker', process)

    def test_track_port_removed_from_merged_config(self):
        """network.ports.track goes too: nothing publishes or listens on it"""
        self.write_tracker_configs(user_ports={'api': 3000, 'track': 3003})

        ports = self.read_yaml(self.run_merge())['network']['ports']

        self.assertNotIn('track', ports)
        self.assertEqual(ports['api'], 3000)

    def test_tracker_removal_is_unconditional(self):
        """Tuned M/N is not a reason to keep settings for code that is gone"""
        self.write_tracker_configs(user_process={
            'tracker': {'enable': True, 'initiate': {'M': 4, 'N': 9}, 'delete': 25}})

        process = self.read_yaml(self.run_merge())['process']

        self.assertNotIn('tracker', process)

    def test_tracker_removal_leaves_the_rest_of_process_alone(self):
        """Only the tracker block goes; the user's other process keys stay"""
        self.write_tracker_configs(user_process={
            'tracker': {'enable': True},
            'detection': {'enable': False, 'pfa': 1e-6},
        })

        process = self.read_yaml(self.run_merge())['process']

        self.assertNotIn('tracker', process)
        self.assertFalse(process['detection']['enable'])
        self.assertEqual(process['detection']['pfa'], 1e-6)

    def test_tracker_absent_from_user_config(self):
        """A user.yml with no tracker block merges without complaint"""
        self.write_tracker_configs(user_process={'detection': {'enable': True}})

        config = self.read_yaml(self.run_merge())

        self.assertNotIn('tracker', config['process'])
        self.assertNotIn('track', config['network']['ports'])

    def test_tracker_removal_does_not_rewrite_user_yml(self):
        """The overlay on disk is untouched, so the removal has to stay in place"""
        self.write_tracker_configs(
            user_process={'tracker': {'enable': True}},
            user_ports={'api': 3000, 'track': 3003})

        self.run_merge()

        user = self.read_yaml(os.path.join(self.config_dir, 'user.yml'))
        self.assertTrue(user['process']['tracker']['enable'])
        self.assertEqual(user['network']['ports']['track'], 3003)


    def test_upstream_chain_written_to_env(self):
        """The chain reaches the proxy as ADSB_UPSTREAMS"""
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), {
            'tar1090': {
                'adsblol_fallback': True,
                'adsb_upstreams': 'https://adsb.retina.fm,https://api.adsb.lol',
                'location': {'latitude': 42.2, 'longitude': -72.7, 'altitude': 80},
            }
        })
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})

        self.run_merge()

        with open(os.path.join(self.config_dir, 'tar1090.env')) as f:
            env = f.read()
        self.assertIn('ADSB_UPSTREAMS=https://adsb.retina.fm,https://api.adsb.lol\n', env)

    def test_upstream_chain_falls_back_to_adsblol_when_unset(self):
        """A config predating the key still produces a usable chain"""
        self.write_yaml(os.path.join(self.defaults_dir, 'default.yml'), {
            'tar1090': {
                'adsblol_fallback': True,
                'location': {'latitude': 42.2, 'longitude': -72.7, 'altitude': 80},
            }
        })
        self.write_yaml(os.path.join(self.defaults_dir, 'forced.yml'), {})

        self.run_merge()

        with open(os.path.join(self.config_dir, 'tar1090.env')) as f:
            env = f.read()
        self.assertIn('ADSB_UPSTREAMS=https://api.adsb.lol\n', env)


class TestAtomicWrites(unittest.TestCase):
    """The compose .env must be replaced whole, never rewritten in place.

    A NUL-filled manifests/.env (seen on ret9573ecda) stops compose loading the
    project, so the node can neither update nor regenerate the file.
    """

    def setUp(self):
        import importlib.util
        script = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'script', 'merge_config.py')
        spec = importlib.util.spec_from_file_location('merge_config', script)
        self.mc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mc)
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir)

    def test_replaces_the_file_rather_than_rewriting_it(self):
        path = os.path.join(self.test_dir, '.env')
        with open(path, 'w') as f:
            f.write('OLD=1\n')
        before = os.stat(path).st_ino

        self.mc.write_file_atomic(path, 'NEW=1\n')

        with open(path) as f:
            self.assertEqual(f.read(), 'NEW=1\n')
        self.assertNotEqual(os.stat(path).st_ino, before)

    def test_leaves_no_temp_file_behind(self):
        path = os.path.join(self.test_dir, '.env')
        self.mc.write_file_atomic(path, 'A=1\n')
        self.assertEqual(os.listdir(self.test_dir), ['.env'])

    def test_env_reaches_both_compose_slots_as_new_files(self):
        root = os.path.join(self.test_dir, 'mender-docker-compose')
        for slot in ('current', 'new'):
            os.makedirs(os.path.join(root, slot, 'manifests'))
        stale = os.path.join(root, 'current', 'manifests', '.env')
        with open(stale, 'wb') as f:
            f.write(b'\x00' * 208)
        self.mc.MENDER_COMPOSE_ROOT = root
        output_dir = os.path.join(self.test_dir, 'config')
        os.makedirs(output_dir)

        self.mc.generate_env_file({'tar1090': {'adsblol_fallback': False}}, output_dir)

        with open(os.path.join(output_dir, 'tar1090.env')) as f:
            expected = f.read()
        for slot in ('current', 'new'):
            with open(os.path.join(root, slot, 'manifests', '.env')) as f:
                self.assertEqual(f.read(), expected)
        self.assertNotIn('\x00', expected)

    def test_every_write_goes_through_write_file_atomic(self):
        # ret9573ecda, 2026-08-27 23:23:18: config.yml, tar1090.env,
        # retina-tracker.yaml and .env were all zeroed by one power cut.
        # Temp-file-and-rename without fsync did not save the two written
        # that way. The only write-mode open() allowed is the helper's own.
        import ast
        script = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'script', 'merge_config.py')
        with open(script) as f:
            tree = ast.parse(f.read())
        writers = []
        for func in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            for call in [n for n in ast.walk(func) if isinstance(n, ast.Call)]:
                name = getattr(call.func, 'id', None) or getattr(call.func, 'attr', None)
                mode = call.args[1].value if len(call.args) > 1 and isinstance(call.args[1], ast.Constant) else 'r'
                if name == 'open' and any(c in str(mode) for c in 'wax'):
                    writers.append(func.name)
                if name in ('copy', 'copyfile', 'rename'):
                    writers.append(func.name)
        self.assertEqual(sorted(set(writers)), ['write_file_atomic'])

    def test_skips_a_slot_that_does_not_exist(self):
        root = os.path.join(self.test_dir, 'mender-docker-compose')
        os.makedirs(os.path.join(root, 'current', 'manifests'))
        self.mc.MENDER_COMPOSE_ROOT = root
        output_dir = os.path.join(self.test_dir, 'config')
        os.makedirs(output_dir)

        self.mc.generate_env_file({'tar1090': {}}, output_dir)

        self.assertFalse(os.path.exists(os.path.join(root, 'new')))


if __name__ == '__main__':
    unittest.main()
