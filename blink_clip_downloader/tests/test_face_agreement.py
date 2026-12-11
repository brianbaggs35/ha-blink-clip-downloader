"""The rule for when two face models, together, name someone."""

from __future__ import annotations

from blink_downloader.vision.face_agreement import agreed_match, people_by_model

FN = "facenet-vggface2"
SF = "opencv-sface"
BOTH = {"Amy": frozenset({FN, SF}), "Ben": frozenset({FN, SF})}


def test_people_by_model_lists_the_models_holding_each_person() -> None:
    held = people_by_model(
        {
            FN: [{"name": "Amy"}, {"name": "Amy"}, {"name": "Ben"}],
            SF: [{"name": "Amy"}],
        }
    )
    assert held == {"Amy": frozenset({FN, SF}), "Ben": frozenset({FN})}


def test_people_by_model_with_nobody_enrolled_is_empty() -> None:
    assert people_by_model({FN: [], SF: []}) == {}


def test_both_models_naming_the_same_person_is_that_person() -> None:
    assert agreed_match({FN: ("Amy", True), SF: ("Amy", True)}, BOTH) == ("Amy", True)


def test_models_naming_different_people_name_nobody() -> None:
    assert agreed_match({FN: ("Amy", True), SF: ("Ben", True)}, BOTH) is None


def test_one_model_naming_someone_the_other_also_knows_is_not_enough() -> None:
    """A stranger one model mistakes for a resident is stopped by the other."""
    assert agreed_match({FN: ("Amy", True), SF: None}, BOTH) is None
    assert agreed_match({FN: None, SF: ("Amy", True)}, BOTH) is None


def test_nobody_named_is_nobody() -> None:
    assert agreed_match({FN: None, SF: None}, BOTH) is None


def test_a_model_that_has_no_photo_of_the_person_cannot_vouch_for_or_against() -> None:
    """Everyone enrolled before ``both`` was switched on is FaceNet's alone, and
    is judged by FaceNet alone, as before."""
    held = {"Amy": frozenset({FN})}
    assert agreed_match({FN: ("Amy", True), SF: None}, held) == ("Amy", True)


def test_a_model_that_knows_nobody_the_other_names_does_not_block_them() -> None:
    held = {"Amy": frozenset({FN}), "Ben": frozenset({SF})}
    assert agreed_match({FN: ("Amy", True), SF: None}, held) == ("Amy", True)


def test_a_model_naming_someone_else_blocks_even_a_one_model_person() -> None:
    held = {"Amy": frozenset({FN}), "Ben": frozenset({FN, SF})}
    assert agreed_match({FN: ("Amy", True), SF: ("Ben", True)}, held) is None


def test_a_model_that_could_not_look_is_left_out_of_the_vote() -> None:
    """With one model down the other runs alone, as if it had been chosen alone."""
    assert agreed_match({FN: ("Amy", True), SF: None}, BOTH, frozenset({SF})) == (
        "Amy",
        True,
    )


def test_a_model_that_could_look_and_found_nothing_is_not_left_out() -> None:
    assert agreed_match({FN: ("Amy", True), SF: None}, BOTH, frozenset()) is None


def test_the_stricter_approval_wins() -> None:
    match = agreed_match({FN: ("Amy", True), SF: ("Amy", False)}, BOTH)
    assert match == ("Amy", False)
