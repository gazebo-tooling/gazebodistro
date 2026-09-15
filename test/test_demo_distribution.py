#!/usr/bin/env python3

# Copyright (c) 2026, Open Source Robotics Foundation
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met:
#
#     * Redistributions of source code must retain the above copyright
#       notice, this list of conditions and the following disclaimer.
#     * Redistributions in binary form must reproduce the above copyright
#       notice, this list of conditions and the following disclaimer in the
#       documentation and/or other materials provided with the distribution.
#     * Neither the name of the Willow Garage, Inc. nor the names of its
#       contributors may be used to endorse or promote products derived from
#       this software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
# ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE
# LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
# CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
# SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
# INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
# CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
# ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
# POSSIBILITY OF SUCH DAMAGE.

"""my_gazebo_demo_distribution extends jetty with no ROS involved (REP-2015).

Runs only with a rosdistro library that parses distribution file version 3
(the KmoM88 fork). With the stock library every test here is skipped, so the
regular CI job stays green. Reads only committed files; no network.
"""

import gzip
import os
import unittest
import xml.etree.ElementTree as ElementTree

import yaml
from rosdistro import get_cached_distribution, get_index
from rosdistro.dependency_walker import DependencyWalker
from rosdistro.distribution_file import DistributionFile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROSDISTRO_DIR = os.path.join(REPO_ROOT, 'rosdistro')
INDEX_URL = 'file://' + os.path.join(ROSDISTRO_DIR, 'index-demo-v4.yaml')
CACHE = os.path.join(
    ROSDISTRO_DIR, 'my_gazebo_demo_distribution-cache.yaml')

DISTRO = 'my_gazebo_demo_distribution'
PACKAGE = 'gz-demo-math'
DEPENDENCY_TYPES = [
    'buildtool', 'buildtool_export', 'build', 'build_export', 'run', 'test']
# A consumer of gz-math alone needs exactly these three from jetty.
EXPECTED_WALK = {'gz-math', 'gz-utils', 'gz-cmake'}


def fork_available():
    try:
        DistributionFile('probe', {
            'type': 'distribution', 'version': 3,
            'repositories': {}, 'release_platforms': {}})
    except AssertionError:
        return False
    return True


def embedded_distribution_file(cache_path):
    with open(cache_path) as f:
        data = yaml.safe_load(f)['distribution_file']
    return data[0] if isinstance(data, list) else data


class TestDemoIndexHasNoRosDistribution(unittest.TestCase):
    """The point of a separate index is that nothing ROS appears in it."""

    def test_index_lists_only_jetty_and_the_demo(self):
        with open(os.path.join(ROSDISTRO_DIR, 'index-demo-v4.yaml')) as f:
            index = yaml.safe_load(f)
        self.assertEqual(
            {'jetty', DISTRO}, set(index['distributions']))

    def test_demo_declares_a_distribution_type(self):
        # ros_buildfarm/ci_job.py asserts distribution_type is ros1 or ros2 and
        # defaults to ros1, so omitting it would silently build with
        # ROS_VERSION=1. There is no value meaning "not a ROS distribution".
        with open(os.path.join(ROSDISTRO_DIR, 'index-demo-v4.yaml')) as f:
            index = yaml.safe_load(f)
        self.assertEqual(
            'ros2', index['distributions'][DISTRO]['distribution_type'])


@unittest.skipUnless(fork_available(), 'needs a rosdistro that parses distribution v3')
class TestDemoExtendsJetty(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.index = get_index(INDEX_URL)
        cls.jetty = get_cached_distribution(cls.index, 'jetty')
        cls.demo = get_cached_distribution(cls.index, DISTRO)

    def test_demo_resolves_every_jetty_package(self):
        missing = set(self.jetty.release_packages) - \
            set(self.demo.release_packages)
        self.assertFalse(missing, 'not merged from jetty: %s' % sorted(missing))

    def test_demo_package_is_released(self):
        self.assertIn(PACKAGE, self.demo.release_packages)

    def test_demo_depends_on_the_distribution_package_name(self):
        # The whole experiment rests on this dependency being gz-math, the
        # name in jetty's distribution file, and not a versioned rosdep key.
        root = ElementTree.fromstring(
            self.demo.get_release_package_xml(PACKAGE))
        depends = {e.text for e in root if e.tag.endswith('depend')}
        self.assertIn('gz-math', depends)
        self.assertNotIn('gz-math9', depends)

    def test_walk_reaches_exactly_three_jetty_packages(self):
        got = DependencyWalker(self.demo).get_recursive_depends(
            PACKAGE, DEPENDENCY_TYPES, ros_packages_only=True)
        self.assertEqual(EXPECTED_WALK, got)

    def test_release_tag_is_literal(self):
        # The point is that the tag is a literal, not a '{upstream_version}'
        # template that only stock ros_buildfarm knows how to expand. Deriving
        # the expectation from the declared version keeps that check honest
        # across releases instead of pinning one version number here, and also
        # catches a tag that has drifted away from the version field.
        package = self.demo.release_packages[PACKAGE]
        release = self.demo.repositories[package.repository_name].release_repository
        tag = release.get_release_tag(PACKAGE)
        self.assertNotIn('{', tag)
        self.assertEqual('%s_%s' % (PACKAGE, release.version), tag)

    def test_release_platforms_match_jetty_exactly(self):
        # A child listing a platform the parent lacks makes merge_extends warn
        # once per platform on every run. Matching jetty keeps the log clean.
        self.assertEqual(
            self.jetty.release_platforms, self.demo.release_platforms)

    def test_cache_embeds_the_extension(self):
        dist_file = embedded_distribution_file(CACHE)
        self.assertEqual(3, dist_file['version'])
        self.assertEqual(1, len(dist_file['extends']))
        self.assertEqual('jetty', dist_file['extends'][0]['distro_name'])
        self.assertEqual(
            'source_rebuild', dist_file['extends'][0]['extension_method'])

    def test_cache_embeds_only_the_demo_repository(self):
        # rosdistro_build_cache must store the unmerged child file; a merged
        # one would hide a stale parent behind a fresh-looking cache.
        dist_file = embedded_distribution_file(CACHE)
        self.assertEqual({'gz-demo-math'}, set(dist_file['repositories']))

    def test_compressed_cache_matches_the_plain_cache(self):
        with open(CACHE, 'rb') as f:
            plain = f.read()
        with gzip.open(CACHE + '.gz', 'rb') as f:
            self.assertEqual(plain, f.read())


if __name__ == '__main__':
    unittest.main()
