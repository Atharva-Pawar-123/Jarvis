"""Release readiness verification tests for JARVIS V3.2.1 (AC-010)."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_requirements_and_dev_aligned_to_v321():
    req = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    req_dev = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    assert "V3.2.1" in req.splitlines()[1]
    assert "V3.2.1" in req_dev
    for pkg in ("ruff", "mypy", "pip-audit"):
        assert pkg in req_dev


def test_pyproject_configures_ruff_and_mypy():
    pyproj = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "[tool.ruff]" in pyproj
    assert "[tool.mypy]" in pyproj


def test_ci_and_hardware_workflows_exist():
    ci_yml = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    hw_yml = (ROOT / ".github" / "workflows" / "hardware-integration.yml").read_text(encoding="utf-8")
    assert "push:" in ci_yml
    assert "ruff" in ci_yml and "mypy" in ci_yml and "pip_audit" in ci_yml
    assert "workflow_dispatch:" in hw_yml
    assert "self-hosted" in hw_yml and "windows" in hw_yml


def test_readme_reflects_local_first_optional_network_and_motion_effects_studio():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "V3.2.1" in readme
    assert "Motion Effects Studio" in readme
    assert "optional network" in readme.lower()


def test_pytest_ini_registers_integration_and_hardware_markers():
    ini = (ROOT / "pytest.ini").read_text(encoding="utf-8")
    assert "integration" in ini
    assert "hardware" in ini
