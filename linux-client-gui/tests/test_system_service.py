from __future__ import annotations

import grp
import pwd
import unittest
from unittest.mock import patch

from sentry.system_service import user_in_control_group


class SystemServiceAuthorizationTests(unittest.TestCase):
    def test_root_is_authorized_without_group_lookup(self):
        with patch("sentry.system_service.grp.getgrnam") as get_group:
            self.assertTrue(user_in_control_group(0))
        get_group.assert_not_called()

    def test_member_of_control_group_is_authorized(self):
        group = grp.struct_group(("softether-sentry", "x", 2401, []))
        user = pwd.struct_passwd(("desktop-user", "x", 1000, 1000, "", "/home/desktop-user", "/bin/sh"))
        with (
            patch("sentry.system_service.grp.getgrnam", return_value=group),
            patch("sentry.system_service.pwd.getpwuid", return_value=user),
            patch("sentry.system_service.os.getgrouplist", return_value=[1000, 2401]),
        ):
            self.assertTrue(user_in_control_group(1000))

    def test_non_member_is_not_authorized(self):
        group = grp.struct_group(("softether-sentry", "x", 2401, []))
        user = pwd.struct_passwd(("other-user", "x", 1001, 1001, "", "/home/other-user", "/bin/sh"))
        with (
            patch("sentry.system_service.grp.getgrnam", return_value=group),
            patch("sentry.system_service.pwd.getpwuid", return_value=user),
            patch("sentry.system_service.os.getgrouplist", return_value=[1001]),
        ):
            self.assertFalse(user_in_control_group(1001))


if __name__ == "__main__":
    unittest.main()
