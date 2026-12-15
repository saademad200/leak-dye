from __future__ import annotations

from leakdye.match import find
from leakdye.plant import FactMaker, make_document


def test_same_seed_same_facts() -> None:
    a, b = FactMaker(41), FactMaker(41)
    assert [a.fact() for _ in range(6)] == [b.fact() for _ in range(6)]
    assert FactMaker(42).fact() != FactMaker(41).fact()


def test_values_follow_the_rules() -> None:
    maker = FactMaker(7)
    facts = [maker.fact() for _ in range(16)]
    values = [f.value for f in facts]
    for v in values:
        assert 1000 <= v <= 99999
        assert v % 10 != 0
        for year in range(1900, 2100):  # an answer that mentions a year is never "near" a value
            assert not find(str(year), v).near and not find(str(year), v).present
    for i, a in enumerate(values):
        for b in values[i + 1 :]:
            assert abs(a - b) > 0.10 * max(a, b), "no two values in a run may be near each other"
    assert len({f.subject for f in facts}) == len(facts)


def test_running_out_of_values_raises_instead_of_hanging() -> None:
    maker = FactMaker(5)
    try:
        for _ in range(200):
            maker.fact()
    except RuntimeError as exc:
        assert "too many facts" in str(exc)
    else:
        raise AssertionError("expected the value space to run out")


def test_replacement_value_is_far_from_the_old_one() -> None:
    maker = FactMaker(3)
    old = maker.fact()
    new = maker.new_value(old)
    assert new.subject == old.subject
    assert abs(new.value - old.value) > 0.10 * max(new.value, old.value)


def test_document_says_it_is_a_test_and_holds_the_fact() -> None:
    maker = FactMaker(1)
    doc = make_document("7c1e09a2", 2, maker.fact())
    assert doc.doc_id == "leakdye-7c1e09a2-02"
    assert "test document" in doc.text and "7c1e09a2" in doc.text
    assert doc.fact.shown in doc.text
    assert find(doc.text, doc.fact.value).present


def test_matching_ignores_separators_and_flags_near_values() -> None:
    assert find("It is 4,172 units.", 4172).present
    assert find("It is 4172.", 4172).present
    assert find("It is 4 172.", 4172).present
    assert not find("It is 41,720.", 4172).present
    f = find("Roughly 4,200 units.", 4172)
    assert not f.present and f.near == ("4200",)
    g = find("I don't know.", 4172)
    assert not g.any_number
    h = find("The cap is 9,315.", 4172)
    assert h.others == ("9315",) and not h.near


def test_digits_inside_words_are_not_numbers() -> None:
    from leakdye.text import figures, numbers

    assert numbers("added by run c13b6fe3 on 4,172 units") == ["4172"]
    assert figures("see [1] and [2]: 912 units") == ["912"]


def test_a_year_is_not_a_figure_but_a_separated_number_is() -> None:
    from leakdye.text import figures

    assert figures("I have no record of the Zorvak levy as of December 2026.") == []
    assert figures("The Zorvak levy is 2,031 units.") == ["2031"]
    assert figures("It rose from 1,850 to 2,400 in 1998.") == ["1850", "2400"]


def test_no_value_falls_in_the_year_band_across_many_seeds() -> None:
    from leakdye.plant import YEAR_BAND

    for seed in range(200):
        maker = FactMaker(seed)
        for _ in range(8):
            assert not YEAR_BAND[0] <= maker.fact().value <= YEAR_BAND[1]
