"""Regression checks for test resource isolation. No Docker engine required."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import docker_recovery as drill
from deploy_smoke import SmokeFailure


class DrillCleanupTests(unittest.TestCase):
    project = "lp-recovery-0123456789abcdef"

    def labels(self, key):
        return json.dumps({"com.docker.compose.project": self.project, "com.docker.compose.volume": key})

    def test_both_mounts_removed_and_other_projects_ignored(self):
        old, new = self.project + "_learnpilot_data", self.project + "_recovery"
        docker = Mock(side_effect=[f"{old}\nother\n{new}", self.labels("learnpilot_data"),
                                   self.labels("recovery"), None, "other"])
        drill.cleanup_volumes(docker, self.project)
        docker.assert_any_call("volume", "rm", old, new)
        self.assertEqual(docker.call_count, 5)

    def test_refuse_mismatched_labels_before_any_removal(self):
        for bad in ["null", self.labels("wrong"), self.labels("recovery").replace(self.project, "other")]:
            docker = Mock(side_effect=[f"{self.project}_learnpilot_data\n{self.project}_recovery",
                                       self.labels("learnpilot_data"), bad])
            with self.subTest(labels=bad), self.assertRaises(SmokeFailure):
                drill.cleanup_volumes(docker, self.project)
            self.assertFalse(any(call.args[:2] == ("volume", "rm") for call in docker.call_args_list))

    def test_https_cleanup_includes_only_the_four_labeled_test_volumes(self):
        keys = sorted(drill.DATA_VOLUMES + drill.TLS_VOLUMES)
        names = [f"{self.project}_{key}" for key in keys]
        other = "learnpilot_caddy_data"
        docker = Mock(side_effect=["\n".join([*names, other]), *(self.labels(key) for key in keys), None, other])
        drill.cleanup_volumes(docker, self.project, https=True)
        docker.assert_any_call("volume", "rm", *names)
        self.assertEqual(docker.call_count, 7)

    def test_incomplete_removal_fails_the_drill(self):
        name = self.project + "_recovery"
        docker = Mock(side_effect=[name, self.labels("recovery"), None, name])
        with self.assertRaisesRegex(SmokeFailure, "still present"):
            drill.cleanup_volumes(docker, self.project)

    def test_preexisting_volume_stops_before_start_or_cleanup(self):
        for https, key in [(False, "recovery"), (True, "caddy_data")]:
            with self.subTest(https=https), tempfile.TemporaryDirectory() as root, patch.object(drill.subprocess, "run") as run:
                run.side_effect = [Mock(stdout=""), Mock(stdout=f"{self.project}_{key}")]
                with patch.object(drill.secrets, "token_hex", return_value=self.project[-16:]):
                    with self.assertRaisesRegex(SmokeFailure, "already exist"):
                        drill.drill(Path(root), "local", https=https)
                self.assertEqual(run.call_count, 2)
                self.assertEqual([call.args[0][1] for call in run.call_args_list], ["ps", "volume"])
