"""Offline checks of how solutions and common lab mixtures are split into parts before each part is identified."""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "lambdas" / "common"))
from gate import mixture_of, solution_parts

def test_mixtures_on_file():
    for q in ("hexanes, mixture of isomers", "Tween 20", "PEG 4000", "agarose, molecular biology grade", "LB broth (Miller)", "Triton X-100", "xylenes"):
        assert mixture_of(q), q

def test_not_a_mixture():
    for q in ("sodium chloride", "ephedrine", "pseudoephedrine hydrochloride"):
        assert not mixture_of(q), q

def test_solutions_split():
    s = solution_parts("2.0 M methylamine in THF")
    assert s and "methylamine" in s[0].lower() and "thf" in s[1].lower()
    s = solution_parts("1 M HCl in diethyl ether")
    assert s and "hcl" in s[0].lower() and "ether" in s[1].lower()

def test_one_compound_is_not_split():
    assert not solution_parts("sodium chloride")
