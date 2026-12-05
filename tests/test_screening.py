import pytest

from app import config, sdn
from app.screening import dob_status, nationality_status, normalize, screen

ENTRIES = [
    {"ent_num": 24306, "name": "VEKSELBERG, Viktor Feliksovich", "type": "individual", "program": "UKRAINE-EO13661",
     "aliases": [], "dobs": ["1957-04-14"], "nationalities": ["Russia"], "remarks": ""},
    {"ent_num": 16666, "name": "TIMCHENKO, Gennady Nikolayevich", "type": "individual", "program": "UKRAINE-EO13661",
     "aliases": ["TIMTCHENKO, Guennadi", "TIMCHENKO, Gennadiy"], "dobs": ["1952-11-09"],
     "nationalities": ["Finland", "Russia"], "remarks": ""},
    {"ent_num": 38241, "name": "POTANIN, Vladimir Olegovich", "type": "individual", "program": "RUSSIA-EO14024",
     "aliases": [], "dobs": ["1961-01-03"], "nationalities": ["Russia"], "remarks": ""},
    {"ent_num": 23483, "name": "KIM, Chol", "type": "individual", "program": "DPRK3",
     "aliases": [], "dobs": ["1964"], "nationalities": [], "remarks": ""},
    {"ent_num": 24303, "name": "RENOVA GROUP", "type": "entity", "program": "UKRAINE-EO13661",
     "aliases": [], "dobs": [], "nationalities": [], "remarks": ""},
]


@pytest.fixture(autouse=True)
def index(monkeypatch):
    monkeypatch.setattr(config, "SCREEN_BACKEND", "memory")  # unit tests never touch Atlas
    sdn.build_index(ENTRIES)


def test_normalize_reorders_and_strips():
    assert normalize("VEKSELBERG, Viktor Feliksovich") == "VIKTOR FELIKSOVICH VEKSELBERG"
    assert normalize("O'Neil-Smith, J.") == "J ONEIL SMITH"
    assert normalize("  Renova   Group  ") == "RENOVA GROUP"


def test_exact_name_scores_100():
    top = screen("Viktor Feliksovich Vekselberg", "1957-04-14", "Russia")[0]
    assert top["ent_num"] == 24306
    assert top["name_score"] == 100
    assert top["dob_status"] == "match"
    assert top["nationality_status"] == "match"


def test_alias_is_scored():
    top = screen("Guennadi Timtchenko", "1952-11-09", None)[0]
    assert top["ent_num"] == 16666
    assert top["name_score"] == 100
    assert top["dob_status"] == "match"
    assert top["nationality_status"] == "unknown"


def test_returns_at_most_five_one_per_entry():
    results = screen("Gennady Timchenko", None, None)
    assert len(results) <= 5
    assert len({r["ent_num"] for r in results}) == len(results)


def test_name_without_patronymic_reaches_the_listed_person():
    top = screen("Viktor Vekselberg", None, None)[0]
    assert (top["ent_num"], top["name_score"]) == (24306, 100)


def test_exact_dob_match_is_kept_beyond_the_top_five():
    crowd = [{"ent_num": 100 + i, "name": "IVANOV, Sergei", "type": "individual", "program": "X", "aliases": [],
              "dobs": ["1950-01-01"], "nationalities": [], "remarks": ""} for i in range(8)]
    crowd[7]["dobs"] = ["1991-08-14"]
    sdn.build_index(crowd)
    results = screen("Sergei Ivanov", "1991-08-14", None)
    assert len(results) == 6
    assert results[-1]["ent_num"] == 107 and results[-1]["dob_status"] == "match"


def test_unrelated_name_scores_low():
    assert screen("Brightwater Office Supply LLC", None, None)[0]["name_score"] < 75


def test_dob_match_and_mismatch():
    assert dob_status("1957-04-14", ["1957-04-14"]) == "match"
    assert dob_status("1991-08-14", ["1957-04-14"]) == "mismatch"


def test_dob_unknown_when_either_side_missing():
    assert dob_status(None, ["1957-04-14"]) == "unknown"
    assert dob_status("1957-04-14", []) == "unknown"


def test_dob_day_and_month_swapped():
    assert dob_status("1961-03-01", ["1961-01-03"]) == "near_miss"


def test_dob_two_digits_transposed():
    assert dob_status("1975-04-14", ["1957-04-14"]) == "near_miss"


def test_dob_one_digit_different():
    assert dob_status("1957-04-15", ["1957-04-14"]) == "near_miss"


def test_dob_year_only_list_entry():
    assert dob_status("1964-09-27", ["1964"]) == "near_miss"
    assert dob_status("1988-05-03", ["1964"]) == "mismatch"


def test_dob_month_and_year_party_date():
    # A register that gives month and year only agrees with a full list date in that month.
    assert dob_status("1961-07", ["1961-07-05"]) == "match"
    assert dob_status("1961-08", ["1961-07-05"]) == "mismatch"


def test_dob_best_status_across_several_list_dates():
    assert dob_status("1957-04-14", ["1950-01-01", "1957-04-14"]) == "match"


def test_nationality_status():
    assert nationality_status("russia", ["Finland", "Russia"]) == "match"
    assert nationality_status("Bulgaria", ["Russia"]) == "mismatch"
    assert nationality_status(None, ["Russia"]) == "unknown"
    assert nationality_status("Russia", []) == "unknown"


def test_parse_remarks_forms():
    dobs, nats = sdn.parse_remarks(
        "DOB 12 Jan 1970; alt. DOB 1971; DOB circa 1969; POB Moscow; nationality Russia; citizen Cyprus.")
    assert dobs == ["1970-01-12", "1971", "1969"]
    assert nats == ["Russia", "Cyprus"]
    assert sdn.parse_remarks("DOB 1970 to 1972")[0] == ["1970", "1971", "1972"]
    assert sdn.parse_remarks("DOB Jul 1961")[0] == ["1961-07"]


def test_parse_files_handles_padding_and_eof_line(tmp_path):
    sdn_file = tmp_path / "sdn.csv"
    alt_file = tmp_path / "alt.csv"
    sdn_file.write_text(
        '24306,"VEKSELBERG, Viktor Feliksovich","individual","UKRAINE-EO13661",-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,"DOB 14 Apr 1957; nationality Russia."\r\n'
        '24303,"RENOVA GROUP",-0- ,"UKRAINE-EO13661",-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- ,-0- \r\n'
        "\x1a\r\n", encoding="latin-1")
    alt_file.write_text(
        '24306,1,"aka","VEKSELBERG, Victor",-0- \r\n\x1a\r\n', encoding="latin-1")
    entries, alias_rows = sdn.parse_files(sdn_file, alt_file)
    assert alias_rows == 1
    assert [e["ent_num"] for e in entries] == [24306, 24303]
    assert entries[0]["type"] == "individual"
    assert entries[0]["dobs"] == ["1957-04-14"]
    assert entries[0]["aliases"] == ["VEKSELBERG, Victor"]
    assert entries[1]["type"] == "entity"
    assert entries[1]["remarks"] == ""


def test_atlas_failure_falls_back_to_memory(monkeypatch):
    from app import screening

    def boom(query):
        raise RuntimeError("search is down")

    monkeypatch.setattr(config, "SCREEN_BACKEND", "atlas")
    monkeypatch.setattr(screening, "_atlas_scores", boom)
    assert screen("Viktor Vekselberg")[0]["ent_num"] == 24306


def test_atlas_empty_answer_is_double_checked_in_memory(monkeypatch):
    from app import screening

    monkeypatch.setattr(config, "SCREEN_BACKEND", "atlas")
    monkeypatch.setattr(screening, "_atlas_scores", lambda query: {})
    assert screen("Viktor Vekselberg")[0]["name_score"] == 100


def test_atlas_candidates_get_the_same_score(monkeypatch):
    from app import screening

    monkeypatch.setattr(config, "SCREEN_BACKEND", "atlas")
    monkeypatch.setattr(screening, "_atlas_scores", lambda query: {24306: 100.0, 16666: 31.0})
    top = screen("Viktor Vekselberg", "1957-04-14")[0]
    assert (top["ent_num"], top["name_score"], top["dob_status"]) == (24306, 100, "match")
