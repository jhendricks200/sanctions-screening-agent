from app.citations import parse_stake, verify_finding, verify_ownership

SOURCE = (
    "Sulzer said on Thursday that Viktor Vekselberg's Renova held 63.42 percent of the "
    "company before the share buyback. Renova is wholly owned by Mr. Vekselberg."
)


def finding(quote, source_type="web", source="https://example.com/a"):
    return {"claim": "c", "source_type": source_type, "source": source, "quote": quote}


def test_exact_quote_verifies():
    out = verify_finding(finding("Renova held 63.42 percent of the company before"), SOURCE)
    assert out["verified"] is True


def test_normalization_ignores_case_spacing_and_punctuation():
    out = verify_finding(finding("renova   HELD 63.42 percent, of the company; before"), SOURCE)
    assert out["verified"] is True


def test_quote_not_in_source_fails():
    out = verify_finding(finding("Renova sold all of its shares in the company"), SOURCE)
    assert out["verified"] is False
    assert out["reason"] == "quote_not_found"


def test_quote_under_six_words_fails():
    out = verify_finding(finding("wholly owned by Mr. Vekselberg"), SOURCE)
    assert out["verified"] is False
    assert out["reason"] == "quote_too_short"


def test_source_never_fetched_fails():
    out = verify_finding(finding("Renova held 63.42 percent of the company before"), None)
    assert out["verified"] is False
    assert out["reason"] == "source_not_fetched"


def test_empty_quote_fails():
    assert verify_finding(finding(""), SOURCE)["verified"] is False


def test_parse_stake_forms():
    assert parse_stake("he owns 60 percent of the shares") == ("exact", [60.0])
    assert parse_stake("holds 63.42% of Sulzer") == ("exact", [63.42])
    assert parse_stake("Timchenko 30 per cent and Rotenberg 25 percent") == ("exact", [30.0, 25.0])
    assert parse_stake("the firm is wholly owned by him") == ("exact", [100.0])
    assert parse_stake("a majority-owned subsidiary of Renova") == ("majority", [])
    assert parse_stake("he keeps a majority stake in the group") == ("majority", [])
    assert parse_stake("together they own less than 50 percent of it") == ("partial", [])
    assert parse_stake("he no longer has any involvement") == (None, [])


def chain(owner, pct):
    return {"owner": owner, "owned": "X", "pct": pct, "finding_index": 0}


def verified(quote):
    return {**finding(quote), "verified": True}


def test_ownership_verifies_with_name_and_matching_figure():
    out = verify_ownership(chain("Valerii Copeichin", 60), verified(
        "Valerii Copeichin owns 60 percent of Cyto Cord Management Ltd"))
    assert out["verified"] is True
    assert out["stake"] == "exact"
    assert out["pct"] == 60


def test_ownership_accepts_surname_only():
    out = verify_ownership(chain("Viktor Vekselberg", 63.42), verified(
        "Vekselberg's Renova held 63.42 percent of the company before"))
    assert out["verified"] is True


def test_ownership_figure_differs_from_reported_pct():
    out = verify_ownership(chain("Valerii Copeichin", 75), verified(
        "Valerii Copeichin owns 60 percent of Cyto Cord Management Ltd"))
    assert out["verified"] is False


def test_ownership_quote_without_owner_name():
    out = verify_ownership(chain("Alisher Usmanov", 55), verified(
        "the founder owns 55 percent of Halcyon Ridge Capital Ltd"))
    assert out["verified"] is False


def test_ownership_quote_without_stake():
    out = verify_ownership(chain("Alisher Usmanov", 0), verified(
        "Alisher Usmanov no longer has any involvement with the company"))
    assert out["verified"] is False


def test_ownership_wholly_owned_counts_as_100():
    out = verify_ownership(chain("Viktor Vekselberg", 100), verified(
        "Renova is wholly owned by Mr. Vekselberg and his family"))
    assert out["verified"] is True
    assert out["pct"] == 100


def test_ownership_majority_counts_as_over_50():
    ok = verify_ownership(chain("Viktor Vekselberg", 63), verified(
        "Viktor Vekselberg holds a majority stake in the Swiss group"))
    assert ok["verified"] is True
    assert ok["stake"] == "majority"
    bad = verify_ownership(chain("Viktor Vekselberg", 40), verified(
        "Viktor Vekselberg holds a majority stake in the Swiss group"))
    assert bad["verified"] is False


def test_ownership_less_than_50_is_partial():
    out = verify_ownership(chain("Mikhail Fridman", 49), verified(
        "Mikhail Fridman and Petr Aven own less than 50 percent of LetterOne"))
    assert out["verified"] is True
    assert out["stake"] == "partial"
    assert out["pct"] is None


def test_ownership_needs_a_verified_finding():
    out = verify_ownership(chain("Valerii Copeichin", 60), {
        **finding("Valerii Copeichin owns 60 percent of Cyto Cord Management Ltd"), "verified": False})
    assert out["verified"] is False


def test_ownership_missing_finding():
    assert verify_ownership(chain("Valerii Copeichin", 60), None)["verified"] is False


def test_quote_with_a_written_out_line_break_verifies():
    # The model sometimes copies across two lines and writes the break as the two characters \ and n.
    source = "SDN entry 49896: PALOMA PRECIOUS DMCC\nType: entity\nProgram: RUSSIA-EO14024"
    finding = {"claim": "x", "source_type": "sdn", "source": "49896",
               "quote": "SDN entry 49896: PALOMA PRECIOUS DMCC\\nType: entity"}
    assert verify_finding(finding, source)["verified"] is True
    # A word that merely starts with n is not swallowed, and a wrong quote still fails.
    assert verify_finding({**finding, "quote": "SDN entry 49896: PALOMA PRECIOUS DMCC\\nType: individual person"}, source)["verified"] is False
