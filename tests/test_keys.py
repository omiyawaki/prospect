from prospect.keys import disambiguate, generate, is_valid


def test_generate_basic():
    assert generate("Example R1 University", 2026, "Assistant Professor in Climate Dynamics") == \
        "ExampleR12026AssistantProfessorClimateDynamics"


def test_disambiguate_appends_suffix():
    taken = {"Example2026Assistant", "Example2026Assistanta"}
    assert disambiguate("Example2026Assistant", taken) == "Example2026Assistantb"


def test_is_valid_rejects_spaces_and_slashes():
    assert is_valid("Example2026Assistant")
    assert not is_valid("Example 2026")
    assert not is_valid("Example/2026")
