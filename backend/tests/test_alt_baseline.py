import pytest

from cif.alt.baseline import baseline_judge_alt


@pytest.mark.parametrize(
    ("alt", "src", "expected_verdict"),
    [
        ("IMG_2041.jpg", "photo.jpg", "inadequate"),
        ("lake.png", "img/lake.png", "inadequate"),
        ("image", "pic.jpg", "inadequate"),
        ("photo", "pic.jpg", "inadequate"),
        ("logo", "logo.svg", "inadequate"),
        ("a", "chart.png", "inadequate"),
        ("image of a sunset", "sunset.jpg", "inadequate"),
        ("Decorative floral border pattern", "img/border.svg", "should_be_decorative"),
        ("Horizontal divider line", "assets/divider.png", "should_be_decorative"),
        ("Spacer", "spacer.gif", "should_be_decorative"),
        ("", "img/border.svg", "good"),
        ("Campers gathered around a crackling campfire at dusk", "campfire.jpg", "good"),
        ("Two-person green dome tent pitched by an alpine lake", "tent.jpg", "good"),
    ],
)
def test_baseline_judge_alt(alt, src, expected_verdict):
    verdict, reason = baseline_judge_alt(alt, src)
    assert verdict == expected_verdict
    assert isinstance(reason, str)
    assert len(reason) > 0
