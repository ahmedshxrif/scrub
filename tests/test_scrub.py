import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from scrub import KINDS, redact  # noqa: E402
from scrub.core import iban_ok, luhn_ok  # noqa: E402

CARD = "4111 1111 1111 1111"          # a well-known test card number
EMIRATES_ID = "784-1990-1234567-6"    # made up, with a correct check digit
IBAN = "AE07 0331 2345 6789 0123 456" # the standard example for the UAE


def kinds(text, **options):
    return [finding.kind for finding in redact(text, **options).findings]


class Checks(unittest.TestCase):
    def test_luhn(self):
        self.assertTrue(luhn_ok(CARD))
        self.assertFalse(luhn_ok("4111 1111 1111 1112"))
        self.assertTrue(luhn_ok(EMIRATES_ID))

    def test_iban(self):
        self.assertTrue(iban_ok(IBAN))
        self.assertTrue(iban_ok("GB82 WEST 1234 5698 7654 32"))
        self.assertFalse(iban_ok("AE07 0331 2345 6789 0123 457"))
        self.assertFalse(iban_ok("hello"))


class Finds(unittest.TestCase):
    def test_email(self):
        self.assertEqual(redact("Write to sara.ali@example.com today.").text, "Write to [EMAIL] today.")

    def test_email_of_any_length_is_removed_whole(self):
        long_local = "a" * 300 + "@example.com"
        self.assertEqual(redact(f"Mail {long_local} now").text, "Mail [EMAIL] now")
        long_label = "sara@" + "b" * 200 + ".example.com"
        self.assertEqual(redact(f"Mail {long_label} now").text, "Mail [EMAIL] now")
        many_labels = "sara@" + ".".join(["mail"] * 20) + ".com"
        self.assertEqual(redact(f"Mail {many_labels} now").text, "Mail [EMAIL] now")
        self.assertEqual(redact("Mail ...sara@example.com.").text, "Mail [EMAIL].")

    def test_email_running_into_punctuation_is_still_removed(self):
        self.assertEqual(redact("x@example.com...and more").text, "[EMAIL]...and more")
        self.assertEqual(redact("x@example.com..y").text, "[EMAIL]..y")
        self.assertEqual(redact("Is it x@example.com?").text, "Is it [EMAIL]?")
        self.assertEqual(redact("(x@example.com-)").text, "([EMAIL]-)")

    def test_things_with_an_at_sign_that_are_not_emails(self):
        for text in ["meet @ 5pm", "@handle said hi", "user@localhost", "a @ b.com", "@", "x@.com"]:
            self.assertNotIn("email", kinds(text), text)

    def test_phones_in_the_usual_gulf_shapes(self):
        for phone in ["+971 50 123 4567", "+971501234567", "00971 4 123 4567", "050 123 4567", "04 123 4567", "+966 55 123 4567", "+44 20 7946 0958"]:
            self.assertEqual(kinds(f"Call {phone} please"), ["phone"], phone)

    def test_card_needs_a_valid_check_digit(self):
        self.assertEqual(kinds(f"Card {CARD}"), ["card"])
        self.assertEqual(kinds("Order 4111 1111 1111 1112"), [])

    def test_emirates_id_is_named_as_such_not_as_a_card(self):
        self.assertEqual(kinds(f"ID {EMIRATES_ID}"), ["emirates_id"])
        self.assertEqual(kinds("ID 784199012345676"), ["emirates_id"])
        self.assertEqual(kinds("ID 784-1990-1234567-5"), [])

    def test_iban(self):
        self.assertEqual(redact(f"Pay into {IBAN} by Friday").text, "Pay into [IBAN] by Friday")

    def test_ip_address(self):
        self.assertEqual(kinds("Server 192.168.1.20 is down"), ["ip"])
        self.assertEqual(kinds("Version 1.2.3.999"), [])

    def test_names_only_when_the_sentence_says_so(self):
        self.assertEqual(redact("Hi, my name is Omar Haddad.").text, "Hi, my name is [NAME].")
        self.assertEqual(redact("Ask for Dr. Layla Nasser at the desk").text, "Ask for Dr. [NAME] at the desk")
        self.assertEqual(kinds("I'm Looking for a fridge in Dubai Mall"), [])
        self.assertEqual(kinds("The Family Hub is in Sharjah"), [])

    def test_known_names_are_removed_wherever_they_appear(self):
        result = redact("Then omar said yes. Omar paid.", names=["Omar"])
        self.assertEqual(result.text, "Then [NAME] said yes. [NAME] paid.")

    def test_digits_in_arabic_script(self):
        self.assertEqual(kinds("اتصل على ٠٥٠ ١٢٣ ٤٥٦٧"), ["phone"])
        self.assertEqual(redact("رقم ٠٥٠ ١٢٣ ٤٥٦٧ الآن").text, "رقم [PHONE] الآن")


class LeavesAlone(unittest.TestCase):
    def test_ordinary_numbers_are_not_personal(self):
        for text in ["It costs 2,199 dirhams.", "Open 09:00 to 22:00 on 17/11/2026.", "It holds 650 litres and is 91.2 cm wide.", "Model RT66CB664622 is in stock.", "Order number 1234567890123456."]:
            self.assertEqual(kinds(text), [], text)

    def test_everything_else_comes_back_untouched(self):
        text = "  Keep\tthe spacing,\n\nthe lines — and the é.  "
        self.assertEqual(redact(text).text, text)

    def test_empty_text(self):
        self.assertEqual(redact("").text, "")

    def test_hostile_input_stays_fast(self):
        import time
        started = time.perf_counter()
        for text in ["a" * 200_000, "1" * 200_000, "+" * 100_000, "a." * 100_000 + "@", ("0 " * 50_000)]:
            redact(text)
        self.assertLess(time.perf_counter() - started, 5)


class Options(unittest.TestCase):
    def test_only_some_kinds(self):
        text = "sara@example.com or +971 50 123 4567"
        self.assertEqual(redact(text, kinds=["email"]).text, "[EMAIL] or +971 50 123 4567")

    def test_unknown_kind_is_an_error(self):
        with self.assertRaises(ValueError):
            redact("x", kinds=["visa"])

    def test_findings_point_at_the_original_text(self):
        text = "Mail sara@example.com now"
        finding = redact(text).findings[0]
        self.assertEqual(text[finding.start:finding.end], "sara@example.com")

    def test_counts(self):
        result = redact("a@b.co and c@d.co and +971 50 123 4567")
        self.assertEqual(result.counts(), {"email": 2, "phone": 1})


class DatesOfBirthAndPassports(unittest.TestCase):
    def test_dates_of_birth_in_common_shapes(self):
        for date in ["12/03/1990", "12-03-1990", "12.03.90", "1990-03-12", "12 March 1990", "12th of March 1990", "Mar 12, 1990", "March 12th, 1990"]:
            for marker in ["born on", "Born", "date of birth is", "Date of Birth:", "DOB", "D.O.B.", "birthdate -"]:
                text = f"Customer {marker} {date}, calls often."
                self.assertEqual(kinds(text), ["dob"], text)
                self.assertNotIn("1990", redact(text).text)

    def test_only_the_date_is_removed(self):
        self.assertEqual(redact("My date of birth is 12/03/1990.").text, "My date of birth is [DOB].")
        self.assertEqual(redact("DOB: 1990-03-12").text, "DOB: [DOB]")

    def test_dates_without_a_birth_marker_are_left_alone(self):
        for text in ["Delivery on 12/03/2025", "Invoice dated 12 March 2025", "Meeting 2025-03-12 at 5pm", "Born to run, 12 units left",
                     "Born in Dubai, shipped 12/03/2025", "The DOB field is required", "Birthday sale ends soon"]:
            self.assertEqual(kinds(text), [], text)

    def test_passport_numbers(self):
        for text in ["My passport number is N1234567.", "Passport: N1234567", "passport no. N1234567", "passport # 123456789", "Passport N1234567"]:
            self.assertEqual(kinds(text), ["passport"], text)
            self.assertNotIn("1234567", redact(text).text)
        self.assertEqual(redact("My passport number is N1234567.").text, "My passport number is [PASSPORT].")

    def test_passport_wording_without_a_number_is_left_alone(self):
        for text in ["Bring your passport tomorrow", "The passport office is closed", "passport renewal takes ABCDEFGH", "Passport 12345", "N1234567 is the order"]:
            self.assertEqual(kinds(text), [], text)

    def test_only_these_kinds(self):
        text = "DOB 12/03/1990, passport N1234567, mail a@b.co"
        self.assertEqual(kinds(text, kinds=["dob"]), ["dob"])
        self.assertEqual(kinds(text, kinds=["passport"]), ["passport"])
        self.assertEqual(sorted(kinds(text)), ["dob", "email", "passport"])

    def test_masked_forms(self):
        self.assertEqual(redact("DOB 12/03/1990", mask=True).text, "DOB **/**/****")
        self.assertEqual(redact("born on 12 March 1990", mask=True).text, "born on ** ***** ****")
        self.assertEqual(redact("passport N1234567", mask=True).text, "passport *****567")


class Masks(unittest.TestCase):
    def masked(self, text, **options):
        return redact(text, mask=True, **options).text

    def test_card_keeps_last_four(self):
        self.assertEqual(self.masked(f"Card {CARD}."), "Card **** **** **** 1111.")
        self.assertEqual(self.masked("Card 4111-1111-1111-1111"), "Card ****-****-****-1111")

    def test_phone_keeps_last_three(self):
        self.assertEqual(self.masked("Call +971 50 123 4567"), "Call +*** ** *** *567")
        self.assertEqual(self.masked("Call 050 123 4567"), "Call *** *** *567")

    def test_email_keeps_only_the_domain(self):
        self.assertEqual(self.masked("Mail omar.haddad@example.com now"), "Mail ***@example.com now")

    def test_emirates_id_iban_ip_and_name(self):
        self.assertEqual(self.masked(f"ID {EMIRATES_ID}"), "ID ***-****-****567-6")
        self.assertEqual(self.masked(f"IBAN {IBAN}"), "IBAN **** **** **** **** ***3 456")
        self.assertEqual(self.masked("Host 192.168.1.42"), "Host *.*.*.42")
        self.assertEqual(self.masked("My name is Omar Haddad."), "My name is O. H..")

    def test_arabic_digits_are_masked_too(self):
        self.assertEqual(self.masked("Call ٠٥٠ ١٢٣ ٤٥٦٧"), "Call *** *** *٥٦٧")

    def test_every_kind_has_a_masked_form(self):
        from scrub.core import mask_value
        samples = {"email": "a@b.co", "card": CARD, "emirates_id": EMIRATES_ID, "iban": IBAN,
                   "phone": "050 123 4567", "ip": "10.0.0.1", "name": "Omar", "dob": "12/03/1990", "passport": "N1234567"}
        self.assertEqual(set(samples), set(KINDS))
        for kind, value in samples.items():
            self.assertNotEqual(mask_value(kind, value), value)

    def test_the_masked_text_never_holds_the_hidden_digits(self):
        out = self.masked(f"{CARD} {EMIRATES_ID}")
        self.assertNotIn("4111", out.replace("1111", ""))
        self.assertNotIn("1990", out)

    def test_findings_still_report_the_original_positions(self):
        result = redact(f"Card {CARD}.", mask=True)
        self.assertEqual((result.findings[0].start, result.findings[0].end), (5, 24))

    def test_text_without_findings_is_unchanged(self):
        self.assertEqual(self.masked("It costs 2,199 dirhams."), "It costs 2,199 dirhams.")


class CommandLine(unittest.TestCase):
    def run_cli(self, *args, text=""):
        return subprocess.run([sys.executable, "-m", "scrub.cli", *args], input=text, capture_output=True, text=True, env={"PYTHONPATH": str(ROOT / "src")})

    def test_reads_standard_input(self):
        result = self.run_cli(text="Mail sara@example.com\n")
        self.assertEqual(result.stdout, "Mail [EMAIL]\n")
        self.assertIn("1 email", result.stderr)

    def test_mask_flag(self):
        result = self.run_cli("--mask", text=f"Card {CARD}, mail sara@example.com\n")
        self.assertEqual(result.stdout, "Card **** **** **** 1111, mail ***@example.com\n")

    def test_json_never_repeats_what_was_removed(self):
        result = self.run_cli("--json", text="Mail sara@example.com")
        payload = json.loads(result.stdout)
        self.assertEqual(payload["counts"], {"email": 1})
        self.assertNotIn("sara", result.stdout)

    def test_check_mode_fails_when_something_is_found(self):
        self.assertEqual(self.run_cli("--check", text="nothing here").returncode, 0)
        self.assertEqual(self.run_cli("--check", text="sara@example.com").returncode, 1)

    def test_a_missing_file_is_a_clean_error(self):
        result = self.run_cli("nope.txt")
        self.assertEqual(result.returncode, 2)
        self.assertIn("error:", result.stderr)


class BulkModes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-m", "scrub.cli", *args], capture_output=True, text=True, env={"PYTHONPATH": str(ROOT / "src")})

    def test_folder_is_cleaned_into_out_and_originals_stay(self):
        source = self.dir / "in"
        (source / "sub").mkdir(parents=True)
        (source / "a.txt").write_text("Mail sara@example.com\n", encoding="utf-8")
        (source / "sub" / "b.txt").write_text(f"Card {CARD}, price 2,199\n", encoding="utf-8")
        result = self.run_cli("--dir", str(source), "--out", str(self.dir / "out"))
        self.assertEqual(result.returncode, 0)
        self.assertEqual((self.dir / "out" / "a.txt").read_text(encoding="utf-8"), "Mail [EMAIL]\n")
        self.assertEqual((self.dir / "out" / "sub" / "b.txt").read_text(encoding="utf-8"), "Card [CARD], price 2,199\n")
        self.assertIn("sara@example.com", (source / "a.txt").read_text(encoding="utf-8"))
        self.assertIn("removed: 1 card, 1 email", result.stderr)

    def test_folder_needs_out_and_refuses_the_same_folder(self):
        self.assertEqual(self.run_cli("--dir", str(self.dir)).returncode, 2)
        self.assertEqual(self.run_cli("--dir", str(self.dir), "--out", str(self.dir)).returncode, 2)

    def test_folder_skips_files_that_are_not_text(self):
        source = self.dir / "in"
        source.mkdir()
        (source / "x.bin").write_bytes(b"\xff\xfe\x00\x80")
        (source / "a.txt").write_text("sara@example.com", encoding="utf-8")
        result = self.run_cli("--dir", str(source), "--out", str(self.dir / "out"))
        self.assertEqual(result.returncode, 0)
        self.assertIn("skipped", result.stderr)
        self.assertFalse((self.dir / "out" / "x.bin").exists())

    def test_folder_check_exits_1_and_writes_nothing(self):
        source = self.dir / "in"
        source.mkdir()
        (source / "a.txt").write_text("sara@example.com", encoding="utf-8")
        self.assertEqual(self.run_cli("--dir", str(source), "--check").returncode, 1)

    def write_csv(self):
        path = self.dir / "data.csv"
        path.write_text('id,notes,city\n1,"Hi, mail sara@example.com please",Dubai\n2,"line one\nCall +971 50 123 4567",Abu Dhabi\n3,"price 2,199",Sharjah\n', encoding="utf-8", newline="")
        return path

    def test_csv_column_is_cleaned_and_other_columns_untouched(self):
        result = self.run_cli(str(self.write_csv()), "--column", "notes")
        self.assertEqual(result.returncode, 0)
        rows = list(csv.reader(io.StringIO(result.stdout, newline="")))
        self.assertEqual(rows[0], ["id", "notes", "city"])
        self.assertEqual(rows[1], ["1", "Hi, mail [EMAIL] please", "Dubai"])
        self.assertEqual(rows[2], ["2", "line one\nCall [PHONE]", "Abu Dhabi"])
        self.assertEqual(rows[3], ["3", "price 2,199", "Sharjah"])
        self.assertIn("removed: 1 email, 1 phone", result.stderr)

    def test_csv_out_file(self):
        out = self.dir / "clean.csv"
        self.assertEqual(self.run_cli(str(self.write_csv()), "--column", "notes", "--out", str(out)).returncode, 0)
        self.assertIn("[EMAIL]", out.read_text(encoding="utf-8"))

    def test_csv_missing_column_is_an_error(self):
        result = self.run_cli(str(self.write_csv()), "--column", "nope")
        self.assertEqual(result.returncode, 2)
        self.assertIn("not found", result.stderr)

    def test_csv_check(self):
        self.assertEqual(self.run_cli(str(self.write_csv()), "--column", "notes", "--check").returncode, 1)
        self.assertEqual(self.run_cli(str(self.write_csv()), "--column", "city", "--check").returncode, 0)


if __name__ == "__main__":
    unittest.main()
