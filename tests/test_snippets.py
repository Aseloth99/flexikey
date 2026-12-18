"""Genişletme değişkenleri ({{tarih}}, {{pano}}, {{imleç}}, {{alan:...}}), yazılışa göre büyük harf ve tetikleyici
çözümü (src/core/snippets.py). Saf mantık: Qt, klavye, pano yok."""

from __future__ import annotations

import datetime as dt
import unittest

import _support  # noqa: F401  (proje kökü sys.path'te)

from src.core import snippets as s

NOW = dt.datetime(2026, 1, 31, 14, 5, 9)        # Cumartesi; ay sonu (ay eklemede taşma denetimi)


def render(text, **kw):
    kw.setdefault("now", NOW)
    return s.render(text, **kw)


class ParseTests(unittest.TestCase):
    def test_names_ignore_case_and_turkish_letters(self):
        for body in ("tarih", "TARİH", "Tarih", "date", "DATE"):
            self.assertEqual(s.parse_token(body).kind, "date", body)
        for body in ("imleç", "İMLEÇ", "imlec", "IMLEC", "cursor"):
            self.assertEqual(s.parse_token(body).kind, "cursor", body)
        for body in ("pano", "PANO", "clipboard"):
            self.assertEqual(s.parse_token(body).kind, "clipboard", body)

    def test_unknown_or_malformed_tokens_stay_as_they_are(self):
        for text in ("{{foo}}", "{{tarih+3x}}", "{{pano:a}}", "{{imleç+1}}", "{{saat+1}}", "{{alan}}", "{{alan:}}",
                     "{tarih}", "{{ }}", "{{tarih\n}}"):
            self.assertEqual(render(text), text, text)
            self.assertFalse(s.has_placeholders(text), text)

    def test_has_placeholders(self):
        self.assertTrue(s.has_placeholders("Merhaba {{alan:Ad}}"))
        self.assertTrue(s.has_placeholders("x {{date:yyyy}} y"))
        self.assertFalse(s.has_placeholders("düz metin {} {x}"))
        self.assertFalse(s.has_placeholders(""))


class DateTests(unittest.TestCase):
    def test_default_formats_follow_the_name_language(self):
        self.assertEqual(render("{{tarih}}"), "31.01.2026")
        self.assertEqual(render("{{date}}"), "2026-01-31")
        self.assertEqual(render("{{saat}} {{time}}"), "14:05 14:05")

    def test_month_and_day_names(self):
        self.assertEqual(render("{{tarih:d MMMM yyyy dddd}}"), "31 Ocak 2026 Cumartesi")
        self.assertEqual(render("{{tarih:ddd d MMM yy}}"), "Cmt 31 Oca 26")
        self.assertEqual(render("{{date:dddd, MMMM d, yyyy}}"), "Saturday, January 31, 2026")
        self.assertEqual(render("{{date:ddd MMM}}"), "Sat Jan")

    def test_twelve_hour_clock_and_markers(self):
        self.assertEqual(render("{{time:h:mm AP}}"), "2:05 PM")
        self.assertEqual(render("{{saat:hh:mm AP}}"), "02:05 ÖS")
        self.assertEqual(render("{{saat:h ap}}"), "2 ös")
        self.assertEqual(render("{{saat:HH:mm:ss}}"), "14:05:09")
        midnight = dt.datetime(2026, 1, 1, 0, 7)
        self.assertEqual(s.format_datetime(midnight, "h:mm AP", "en"), "12:07 AM")
        self.assertEqual(s.format_datetime(midnight, "H:m", "tr"), "0:7")

    def test_quoted_text_is_literal(self):
        self.assertEqual(render("{{tarih:'Bugün' d MMMM}}"), "Bugün 31 Ocak")
        self.assertEqual(render("{{tarih:dd''MM}}"), "31'01")
        self.assertEqual(render("{{date:'day' d}}"), "day 31")    # tırnak içindeki d harf olarak kalır

    def test_offsets(self):
        self.assertEqual(render("{{tarih+1}}"), "01.02.2026")
        self.assertEqual(render("{{tarih-1}}"), "30.01.2026")
        self.assertEqual(render("{{tarih+2h}}"), "14.02.2026")
        self.assertEqual(render("{{date+1w}}"), "2026-02-07")
        self.assertEqual(render("{{tarih+1a}}"), "28.02.2026")          # ay sonu taşmaz
        self.assertEqual(render("{{date+1m:yyyy-MM-dd}}"), "2026-02-28")
        self.assertEqual(render("{{tarih-1y:yyyy}}"), "2025")
        self.assertEqual(render("{{tarih + 3 gün}}"), "03.02.2026")
        leap = dt.datetime(2024, 2, 29)
        self.assertEqual(s.format_datetime(s.shift_date(leap, 1, "y"), "yyyy-MM-dd"), "2025-02-28")

    def test_out_of_range_offset_keeps_the_token(self):
        self.assertEqual(render("{{tarih+99999y}}"), "{{tarih+99999y}}")


class ClipboardCursorFieldTests(unittest.TestCase):
    def test_clipboard_is_read_once_with_normalized_line_breaks(self):
        calls = []

        def clip():
            calls.append(1)
            return "a\r\nb\rc"
        self.assertEqual(render("{{pano}}-{{clipboard}}", clipboard=clip), "a\nb\nc-a\nb\nc")
        self.assertEqual(len(calls), 1)

    def test_clipboard_is_not_read_without_the_variable_and_failures_are_empty(self):
        def boom():
            raise OSError("pano kilitli")
        self.assertEqual(render("x {{tarih}}", clipboard=boom), "x 31.01.2026")
        self.assertEqual(render("[{{pano}}]", clipboard=boom), "[]")
        self.assertEqual(render("[{{pano}}]", clipboard=lambda: None), "[]")

    def test_cursor_marks_the_first_place_only(self):
        text = render("Sayın {{imleç}},\n\nSaygılarımla{{cursor}}")
        self.assertEqual(s.split_cursor(text), ("Sayın ,\n\nSaygılarımla", len(",\n\nSaygılarımla")))
        self.assertEqual(s.split_cursor(render("yok")), ("yok", 0))
        self.assertEqual(s.split_cursor("a\r\nb" + s.CURSOR_MARK + "c\r\nd"), ("a\r\nbc\r\nd", 3))

    def test_a_stray_marker_in_the_text_is_dropped(self):
        self.assertEqual(render("a" + s.CURSOR_MARK + "b"), "ab")

    def test_markers_in_the_clipboard_or_a_field_never_move_the_cursor(self):
        text = render("{{pano}}|{{alan:Ad}}|{{imleç}}son", clipboard=lambda: "p" + s.CURSOR_MARK + "q",
                      values={"ad": "a" + s.CURSOR_MARK + "b"})
        self.assertEqual(s.split_cursor(text), ("pq|ab|son", 3))

    def test_long_clipboard_is_cut(self):
        self.assertEqual(len(render("{{pano}}", clipboard=lambda: "x" * 25000)), s.MAX_CLIPBOARD_CHARS)

    def test_cursor_steps_count_what_you_see(self):
        for tail, steps in (("e\u0301x", 2),                         # é (birleşen işaret) + x
                            ("\U0001F44D\U0001F3FD!", 2),             # ten rengi
                            ("\U0001F468\u200d\U0001F469\u200d\U0001F467", 1),   # aile (ZWJ)
                            ("\U0001F1F9\U0001F1F7\U0001F1E9\U0001F1EA", 2),   # iki bayrak
                            ("\u2764\ufe0f", 1),                        # varyant seçici
                            ("a\r\nb", 3), ("", 0)):
            self.assertEqual(s.split_cursor("x" + s.CURSOR_MARK + tail)[1], steps, repr(tail))

    def test_fields_are_asked_once_in_order(self):
        fields = s.fields_of("{{alan:Ad}} {{field:ad=Z}} {{alan:Ünvan=Bay|Bayan|Bay}} {{alan:Şehir=Ankara}}")
        self.assertEqual([(f.label, f.default, f.choices) for f in fields],
                         [("Ad", "", ()), ("Ünvan", "Bay", ("Bay", "Bayan")), ("Şehir", "Ankara", ())])
        self.assertEqual(fields[0].key, "ad")

    def test_values_fill_every_occurrence_and_defaults_are_shared(self):
        text = "{{alan:Ad}} / {{ALAN:ad=yok}} / {{alan:Şehir=Ankara}}"
        self.assertEqual(render(text, values={"ad": "Ayşe"}), "Ayşe / Ayşe / Ankara")
        self.assertEqual(render(text), " /  / Ankara")       # ilk geçişin varsayılanı geçerli
        self.assertEqual(render("{{alan:Not}}", values={"not": "a\r\nb"}), "a\nb")

    def test_rich_text_escapes_inserted_values(self):
        html = "<p>{{alan:Ad}} {{pano}}</p>"
        self.assertEqual(render(html, values={"ad": "<b>&"}, clipboard=lambda: "x\ny", rich=True),
                         "<p>&lt;b&gt;&amp; x<br>y</p>")

    def test_preview_never_reads_the_clipboard_and_shows_names(self):
        self.assertEqual(s.preview("{{tarih}} {{pano}} {{alan:Ad}}{{imleç}}!", now=NOW),
                         "31.01.2026 [Pano] [Ad]│!")
        self.assertEqual(s.preview("{{clipboard}}", "en", now=NOW), "[Clipboard]")


class CaseTests(unittest.TestCase):
    def test_turkish_and_plain_rules(self):
        self.assertEqual(s.upper_text("istanbul ılık", True), "İSTANBUL ILIK")
        self.assertEqual(s.upper_text("istanbul", False), "ISTANBUL")
        self.assertEqual(s.lower_text("İSTANBUL ILIK", True), "istanbul ılık")
        self.assertEqual(s.capitalize_first("  imza", True), "  İmza")
        self.assertEqual(s.capitalize_first("  imza", False), "  Imza")
        self.assertEqual(s.capitalize_first("123", True), "123")

    def test_only_lowercase_triggers_adapt(self):
        for trigger in ("imza", ";mail", "adres1", "ıd"):
            self.assertTrue(s.is_case_adaptable(trigger), trigger)
        for trigger in ("İmza", "Mail", ";;", "123", ""):
            self.assertFalse(s.is_case_adaptable(trigger), trigger)

    def test_variants_of_a_trigger_with_i(self):
        self.assertEqual(s.case_variants("imza"), {
            "İmza": s.CaseForm("cap", True), "Imza": s.CaseForm("cap", False),
            "İMZA": s.CaseForm("upper", True), "IMZA": s.CaseForm("upper", False)})

    def test_variants_without_i_have_one_form(self):
        self.assertEqual(s.case_variants("btw"), {"Btw": s.CaseForm("cap", None), "BTW": s.CaseForm("upper", None)})
        self.assertEqual(set(s.case_variants(";mail")), {";Mail", ";MAİL", ";MAIL"})
        self.assertEqual(s.case_variants("İmza"), {})

    def test_adapting_the_text(self):
        text = "iyi çalışmalar"
        self.assertEqual(s.adapt_case(text, None), text)
        self.assertEqual(s.adapt_case(text, s.CaseForm("cap", True)), "İyi çalışmalar")
        self.assertEqual(s.adapt_case(text, s.CaseForm("upper", True)), "İYİ ÇALIŞMALAR")
        self.assertEqual(s.adapt_case("is it", s.CaseForm("upper", False)), "IS IT")
        # biçim kuralı söylemiyor: Türkçe harf varsa Türkçe, yoksa arayüz dili
        self.assertEqual(s.adapt_case("iyi günler", s.CaseForm("upper", None), False), "İYİ GÜNLER")
        self.assertEqual(s.adapt_case("best wishes", s.CaseForm("upper", None), False), "BEST WISHES")
        self.assertEqual(s.adapt_case("bilgi", s.CaseForm("upper", None), True), "BİLGİ")
        self.assertEqual(s.adapt_case("bilgi", s.CaseForm("cap", None), True), "Bilgi")

    def test_the_text_itself_decides_the_rule_before_the_typed_trigger(self):
        # ABD klavyesinde "IMZA" yazıldı ama metin Türkçe: Türkçe kural
        self.assertEqual(s.adapt_case("iyi günler", s.CaseForm("upper", False)), "İYİ GÜNLER")
        # Türkçe klavyede "İMZA" yazıldı ama metin İngilizce (w): ABD kuralı
        self.assertEqual(s.adapt_case("with kind regards", s.CaseForm("upper", True)), "WITH KIND REGARDS")
        self.assertEqual(s.adapt_case("bilgi", s.CaseForm("upper", False), True), "BILGI", "no evidence: the typing")

    def test_addresses_keep_their_letters(self):
        for text in ("ayse.yilmaz@example.com", "https://example.com/İndir?id=a", "www.example.com",
                     "  info@example.org  "):
            self.assertEqual(s.adapt_case(text, s.CaseForm("upper", True)), text)
        self.assertEqual(s.adapt_case("adres: example.com", s.CaseForm("cap", True)), "Adres: example.com")


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.index = s.build_index([
            ("imza", True, False),          # harf uyumlu
            ("İmza", False, False),         # ayrı bir kayıt: birebir yazılınca o kazanır
            ("btw", False, False),          # harf uyumu kapalı
            (":tr", True, True),            # boşluk beklemeden, harf uyumlu
            ("tr", False, True),            # daha kısa, boşluk beklemeden
        ])

    def test_exact_trigger_wins_over_a_variant(self):
        self.assertEqual(self.index.match_word("İmza"), s.Hit("İmza", "İmza", None))

    def test_variants_resolve_to_the_adapting_record(self):
        self.assertEqual(self.index.match_word("IMZA"), s.Hit("imza", "IMZA", s.CaseForm("upper", False)))
        self.assertEqual(self.index.match_word("İMZA"), s.Hit("imza", "İMZA", s.CaseForm("upper", True)))
        self.assertEqual(self.index.match_word("Imza"), s.Hit("imza", "Imza", s.CaseForm("cap", False)))
        self.assertEqual(self.index.match_word("imza"), s.Hit("imza", "imza", None))

    def test_records_without_adapting_match_only_as_written(self):
        self.assertIsNone(self.index.match_word("Btw"))
        self.assertIsNotNone(self.index.match_word("btw"))
        self.assertIsNone(self.index.match_word("xbtw"), "space-triggered words match whole")

    def test_immediate_triggers_match_the_end_at_a_word_boundary(self):
        self.assertEqual(self.index.match_suffix(":tr").trigger, ":tr")       # en uzun eşleşme
        self.assertEqual(self.index.match_suffix("(:TR").typed, ":TR")
        self.assertEqual(self.index.match_suffix(".tr").trigger, "tr")
        self.assertIsNone(self.index.match_suffix("atr"), "never in the middle of a word")
        # işaretle başlayan tetikleyici kendi sınırını taşır: harften sonra da genişler
        self.assertEqual(self.index.match_suffix("x:tr").trigger, ":tr")
        self.assertIsNone(self.index.match_suffix("a_tr"), "underscore is part of a word")
        self.assertIsNone(self.index.match_suffix("_tr"), "unknown place (the caller adds '_')")
        self.assertEqual(self.index.match_suffix("_:tr").trigger, ":tr")
        self.assertIsNone(self.index.match_word(":tr"), "immediate triggers are not space-triggered")
        self.assertIsNone(s.TriggerIndex().match_suffix("abc"))

    def test_a_record_registered_first_wins_a_shared_variant(self):
        index = s.build_index([("ab", True, False), ("Ab", False, False), ("ab2", True, False)])
        self.assertEqual(index.match_word("Ab").trigger, "Ab")
        index = s.build_index([("ımza", True, False), ("imza", True, False)])
        # "IMZA": ımza için iki kuralda aynı biçim (None), imza için ABD kuralı: kural belirtmeyen önce gelir
        self.assertEqual(index.match_word("IMZA").trigger, "ımza")


if __name__ == "__main__":
    unittest.main()
