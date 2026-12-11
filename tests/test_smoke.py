from _pytest.capture import CaptureFixture

from poker_intelligence import main


def test_main_is_callable() -> None:
    assert callable(main)


def test_main_runs(capsys: CaptureFixture[str]) -> None:
    main()
    out = capsys.readouterr().out
    assert "Hello from poker-intelligence!" in out
