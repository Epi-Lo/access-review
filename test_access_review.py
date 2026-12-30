import csv
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date

from access_review import LEAVER_COLS, find_admins, find_dormant, find_duplicates, find_leavers, find_no_id, load, login_after_leave


def user(uid, status="active", last_login="2026-11-01"):
    return {"user_id": uid, "name": "x", "status": status, "last_login": last_login}


def leaver(eid, leave_date="2026-09-30"):
    return {"employee_id": eid, "name": "x", "leave_date": leave_date}


class FindLeaversTest(unittest.TestCase):
    def test_exact_id(self):
        count, found = find_leavers([user("E1004"), user("E1005")], [leaver("E1004")])
        self.assertEqual(count, 2)
        self.assertEqual(len(found), 1)

    def test_hr_id_with_space_and_small_letter(self):
        # this one was missed in the first version, report said no leaver at all
        _, found = find_leavers([user("E1004"), user("E1006")], [leaver("e1004"), leaver(" E1006")])
        self.assertEqual(len(found), 2)

    def test_disabled_account_not_counted(self):
        count, found = find_leavers([user("E1003", status="disabled")], [leaver("E1003")])
        self.assertEqual(count, 0)
        self.assertEqual(found, [])

    def test_status_with_big_letter_still_active(self):
        # "Active" used to give 0 active and 0 finding, no warning at all
        count, found = find_leavers([user("E1004", status="Active")], [leaver("E1004")])
        self.assertEqual(count, 1)
        self.assertEqual(len(found), 1)

    def test_blank_ids_not_matched(self):
        _, found = find_leavers([user("")], [leaver("")])
        self.assertEqual(found, [])
        self.assertEqual(len(find_no_id([user("")])), 1)

    def test_leaver_after_as_of_not_flagged(self):
        # hr export sometimes got staff leaving next month, not a leaver yet as of aug end
        users = [user("E1004"), user("E1006")]
        leavers = [leaver("E1004", "2026-09-30"), leaver("E1006", "2026-07-31")]
        _, found = find_leavers(users, leavers, date(2026, 8, 31))
        self.assertEqual([u["user_id"] for u, _ in found], ["E1006"])
        # leaving on as_of itself still count
        _, on_day = find_leavers(users, leavers, date(2026, 9, 30))
        self.assertEqual([u["user_id"] for u, _ in on_day], ["E1004", "E1006"])

    def test_blank_leave_date_with_as_of_still_flagged(self):
        # hr sometimes leave the date empty, cannot skip just because as_of is set
        _, found = find_leavers([user("E1004")], [leaver("E1004", "")], date(2026, 8, 31))
        self.assertEqual(len(found), 1)


class LoginAfterLeaveTest(unittest.TestCase):
    def test_login_after_leave_date(self):
        # left 09-30 but still login on 10-12, someone using the account already
        self.assertTrue(login_after_leave(user("E1004", last_login="2026-10-12"), leaver("E1004")))

    def test_never_login_leaver_no_crash(self):
        self.assertFalse(login_after_leave(user("E1010", last_login=""), leaver("E1010")))

    def test_hr_leave_date_empty_no_crash(self):
        # hr sometimes leave the date empty, main branch still print the report before
        no_date = dict(leaver("E1004"), leave_date="")
        self.assertFalse(login_after_leave(user("E1004", last_login="2026-10-12"), no_date))


class FindDormantTest(unittest.TestCase):
    def test_old_login_is_dormant(self):
        users = [user("E1001", last_login="2026-11-01"), user("E1009", last_login="2026-05-20")]
        dormant = find_dormant(users, date(2026, 11, 18), set())
        self.assertEqual([u["user_id"] for u in dormant], ["E1009"])

    def test_leaver_not_listed_again(self):
        users = [user("E1006", last_login="2026-08-01")]
        dormant = find_dormant(users, date(2026, 11, 18), {"E1006"})
        self.assertEqual(dormant, [])

    def test_exactly_90_days_is_dormant(self):
        # 2026-08-20 to 2026-11-18 is 90 days, was missed because of <
        dormant = find_dormant([user("E2001", last_login="2026-08-20")], date(2026, 11, 18), set())
        self.assertEqual(len(dormant), 1)

    def test_never_login_is_dormant(self):
        dormant = find_dormant([user("E2002", last_login="")], date(2026, 11, 18), set())
        self.assertEqual(len(dormant), 1)

    def test_60_day_policy_catches_70_day_old_login(self):
        # 2026-09-09 to 2026-11-18 is 70 days, 90 day rule miss it but 60 day policy should list
        users = [user("E2003", last_login="2026-09-09")]
        self.assertEqual(find_dormant(users, date(2026, 11, 18), set()), [])
        self.assertEqual(len(find_dormant(users, date(2026, 11, 18), set(), days=60)), 1)


class FindAdminsTest(unittest.TestCase):
    def test_active_admin_listed(self):
        users = [dict(user("E1002"), role="admin"), dict(user("E1001"), role="user")]
        self.assertEqual([u["user_id"] for u in find_admins(users)], ["E1002"])

    def test_disabled_admin_not_listed(self):
        users = [dict(user("E1003", status="disabled"), role="admin")]
        self.assertEqual(find_admins(users), [])

    def test_superuser_also_count_as_admin(self):
        users = [dict(user("E1007"), role="superuser")]
        self.assertEqual([u["user_id"] for u in find_admins(users)], ["E1007"])

    def test_ad_and_windows_admin_names_also_listed(self):
        # AD export write the group name, big letter and plural
        users = [dict(user("E1008"), role="Domain Admins"), dict(user("E1009"), role="Administrator")]
        self.assertEqual([u["user_id"] for u in find_admins(users)], ["E1008", "E1009"])

    def test_multiple_roles_in_one_cell(self):
        # one cell got more than one group, and admin_viewer should not count
        users = [
            dict(user("E1010"), role="finance, admin"),
            dict(user("E1011"), role="Users; Domain Admins"),
            dict(user("E1012"), role="finance, admin_viewer"),
        ]
        self.assertEqual([u["user_id"] for u in find_admins(users)], ["E1010", "E1011"])


class FindDuplicatesTest(unittest.TestCase):
    def test_two_active_accounts_same_id(self):
        # person changed team and got a second login, old one still active
        users = [
            user("E1001"),
            user(" e1001"),
            user("E1002"),
            user("E1002", status="disabled"),
        ]
        dups = find_duplicates(users)
        self.assertEqual(list(dups.keys()), ["E1001"])
        self.assertEqual(len(dups["E1001"]), 2)

    def test_blank_ids_not_counted_as_duplicate(self):
        # blank ids already listed under no user_id, two blanks not same person
        self.assertEqual(find_duplicates([user(""), user(" ")]), {})


class CommandLineTest(unittest.TestCase):
    def test_days_option_changes_the_dormant_rule(self):
        here = os.path.dirname(os.path.abspath(__file__))
        result = subprocess.run(
            [sys.executable, "access_review.py", "sample/users.csv", "sample/leavers.csv", "2026-11-18", "--days", "60"],
            cwd=here, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("no login for 60+ days", result.stdout)

    def test_report_marks_login_after_leaving(self):
        here = os.path.dirname(os.path.abspath(__file__))
        result = subprocess.run(
            [sys.executable, "access_review.py", "sample/users.csv", "sample/leavers.csv", "2026-11-18"],
            cwd=here, capture_output=True, text=True,
        )
        e1004 = [line for line in result.stdout.splitlines() if "E1004" in line][0]
        self.assertIn("login after leaving", e1004)

    def test_out_csv_one_row_per_finding(self):
        # workpaper need the list as a file, copy from the screen easy to miss one
        here = os.path.dirname(os.path.abspath(__file__))
        out = os.path.join(tempfile.mkdtemp(), "findings.csv")
        result = subprocess.run(
            [sys.executable, "access_review.py", "sample/users.csv", "sample/leavers.csv", "2026-11-18", "--out", out],
            cwd=here, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        with open(out, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        os.remove(out)
        found = sorted((r["finding"], r["user_id"]) for r in rows)
        # E1006 is leaver and admin, so 2 rows
        self.assertEqual(found, [("admin", "E1002"), ("admin", "E1006"), ("dormant", "E1009"),
                                 ("leaver", "E1004"), ("leaver", "E1006")])
        e1004 = [r for r in rows if r["user_id"] == "E1004"][0]
        self.assertIn("login after leaving", e1004["detail"])

    def test_duplicate_user_id_in_report_and_out_csv(self):
        here = os.path.dirname(os.path.abspath(__file__))
        tmp_dir = tempfile.mkdtemp()
        users_csv = os.path.join(tmp_dir, "users.csv")
        out_csv = os.path.join(tmp_dir, "findings.csv")
        with open(users_csv, "w", encoding="utf-8") as f:
            f.write("user_id,name,status,last_login\n")
            f.write("E1001,Wong Ka Ming,active,2026-11-02\n")
            f.write("e1001,Wong Ka Ming (old),active,2026-10-15\n")
        try:
            result = subprocess.run(
                [sys.executable, "access_review.py", users_csv, "sample/leavers.csv", "2026-11-18", "--out", out_csv],
                cwd=here, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("duplicate active user_id", result.stdout)
            with open(out_csv, newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        finally:
            for p in (users_csv, out_csv):
                if os.path.exists(p):
                    os.remove(p)
            os.rmdir(tmp_dir)
        dup_rows = [r for r in rows if r["finding"] == "duplicate"]
        self.assertEqual(len(dup_rows), 2)
        self.assertIn("2 active accounts", dup_rows[0]["detail"])

    def test_as_of_skips_leaver_after_review_date(self):
        # sample E1004 left 2026-09-30, so an aug-end review shouldn't flag them yet
        here = os.path.dirname(os.path.abspath(__file__))
        tmp_dir = tempfile.mkdtemp()
        out_csv = os.path.join(tmp_dir, "findings.csv")
        try:
            result = subprocess.run(
                [sys.executable, "access_review.py", "sample/users.csv", "sample/leavers.csv", "2026-08-31", "--out", out_csv],
                cwd=here, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("1 leaver(s) still active:", result.stdout)
            with open(out_csv, newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        finally:
            if os.path.exists(out_csv):
                os.remove(out_csv)
            os.rmdir(tmp_dir)
        leaver_ids = [r["user_id"] for r in rows if r["finding"] == "leaver"]
        self.assertEqual(leaver_ids, ["E1006"])

    def test_bad_as_of_date_tell_format(self):
        # typed 30/09/2026 by habit, before this just dump a traceback
        here = os.path.dirname(os.path.abspath(__file__))
        result = subprocess.run(
            [sys.executable, "access_review.py", "sample/users.csv", "sample/leavers.csv", "30/09/2026"],
            cwd=here, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("yyyy-mm-dd", result.stdout)


class LoadTest(unittest.TestCase):
    def test_wrong_file_path_no_traceback(self):
        # typo in csv path also used to dump traceback, just say cannot open
        here = os.path.dirname(os.path.abspath(__file__))
        result = subprocess.run(
            [sys.executable, "access_review.py", "no_such_users.csv", "sample/leavers.csv", "2026-11-18"],
            cwd=here, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("no_such_users.csv", result.stdout)

    def test_missing_column_exit(self):
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as f:
            f.write("staff_id,name,leave_date\nE1004,x,2026-09-30\n")
        try:
            with self.assertRaises(SystemExit):
                load(f.name, LEAVER_COLS)
        finally:
            os.remove(f.name)

    def test_excel_changed_date_tell_which_line(self):
        # open in excel then save, leave_date become 30/09/2026, before this = traceback
        here = os.path.dirname(os.path.abspath(__file__))
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as f:
            f.write("employee_id,name,leave_date\nE1003,x,2026-06-30\nE1004,x,30/09/2026\n")
        try:
            result = subprocess.run(
                [sys.executable, "access_review.py", "sample/users.csv", f.name, "2026-11-18"],
                cwd=here, capture_output=True, text=True,
            )
        finally:
            os.remove(f.name)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("line 3", result.stdout)
        self.assertIn("30/09/2026", result.stdout)

    def test_excel_changed_last_login_also_tell(self):
        # system side export also can go through excel
        here = os.path.dirname(os.path.abspath(__file__))
        with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as f:
            f.write("user_id,name,status,last_login\nE1001,x,active,12/10/2026\n")
        try:
            result = subprocess.run(
                [sys.executable, "access_review.py", f.name, "sample/leavers.csv", "2026-11-18"],
                cwd=here, capture_output=True, text=True,
            )
        finally:
            os.remove(f.name)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("line 2", result.stdout)
        self.assertIn("12/10/2026", result.stdout)


if __name__ == "__main__":
    unittest.main()
