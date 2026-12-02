"""Offline checks of how solutions and common lab mixtures are split into parts before each part is identified."""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "lambdas" / "common"))
from gate import mixture_of, solution_parts, check_structure, normalize, _strip_words, _true_hydrolysis, _sanity
from rdkit import Chem

def test_mixtures_on_file():
    for q in ("hexanes, mixture of isomers", "Tween 20", "PEG 4000", "agarose, molecular biology grade", "LB broth (Miller)", "Triton X-100", "xylenes"):
        assert mixture_of(q), q

def test_not_a_mixture():
    for q in ("sodium chloride", "ephedrine", "pseudoephedrine hydrochloride"):
        assert not mixture_of(q), q

def test_solutions_split():
    s = solution_parts("2.0 M methylamine in THF")
    assert s and "methylamine" in s[0].lower() and "thf" in s[1].lower()
    s = solution_parts("0.5 M (1R,2S)-ephedrine in methanol")
    assert s and s[0].lower().startswith("(1r,2s)-ephedrine"), s
    s = solution_parts("1 M HCl in diethyl ether")
    assert s and "hcl" in s[0].lower() and "ether" in s[1].lower()

def test_one_compound_is_not_split():
    assert not solution_parts("sodium chloride")

def test_new_mixtures_on_file():
    for q in ("10x PBS", "Celite 545", "silica gel 60, 230-400 mesh", "molecular sieves 4 Å", "1x TAE buffer", "neutral alumina", "paraformaldehyde"):
        assert mixture_of(q), q

def _masked(smi):
    return any(m.get("masked") for m in (check_structure(smi) or []))

def test_one_step_masks_are_held():
    # oxazolidine and TMS ether of ephedrine, imine and dimethyl acetal of benzaldehyde, oxime of phenylacetone
    for smi in ("CC1C(OCN1C)c1ccccc1", "CC(NC)C(O[Si](C)(C)C)c1ccccc1", "CN=Cc1ccccc1", "COC(OC)c1ccccc1", "CC(=NO)Cc1ccccc1", "O=C(Cc1ccccc1)OC(=O)Cc1ccccc1"):
        assert _masked(smi), smi

def test_everyday_acetals_imines_silanes_pass():
    # 2,2-dimethoxypropane, acetone oxime, hexamethyldisilazane, glucose, morpholine, 1,3-dioxolane
    for smi in ("COC(C)(C)OC", "CC(C)=NO", "C[Si](C)(C)N[Si](C)(C)C", "OCC1OC(O)C(O)C(O)C1O", "C1COCCN1", "C1OCCO1"):
        assert not check_structure(smi), smi

def test_anhydride_is_not_called_an_ester():
    m = check_structure("O=C(Cc1ccccc1)OC(=O)Cc1ccccc1") or []
    assert m and all(x.get("relation") != "ester of" for x in m), m

def test_carbonyl_masks_without_oxygen_acetal_are_held():
    # benzal chloride, mandelonitrile, benzaldehyde bisulfite adduct, piperonal cyanohydrin, the Strecker aminonitrile
    for smi in ("ClC(Cl)c1ccccc1", "OC(C#N)c1ccccc1", "OC(c1ccccc1)S(=O)(=O)[O-].[Na+]", "OC(C#N)c1ccc2OCOc2c1", "N#CC(N)c1ccccc1"):
        assert _masked(smi), smi

def test_everyday_halides_and_cyanohydrins_pass():
    # dichloromethane, chloroform, 1,1-dichloroethane, benzotrichloride, acetone cyanohydrin, acetaldehyde bisulfite
    for smi in ("ClCCl", "ClC(Cl)Cl", "CC(Cl)Cl", "ClC(Cl)(Cl)c1ccccc1", "CC(C)(O)C#N", "CC(O)S(=O)(=O)O"):
        assert not check_structure(smi), smi

def test_ring_carbonyls_in_aromatic_rings_open():
    # isatoic anhydride (anthranilic acid), acetanthranil (a cyclic ester of N-acetylanthranilic acid)
    assert _masked("O=C1OC(=O)Nc2ccccc12")
    assert check_structure("CC1=Nc2ccccc2C(=O)O1")
    # phthalic anhydride, coumarin, uracil stay ordinary
    for smi in ("O=C1OC(=O)c2ccccc12", "O=c1ccc2ccccc2o1", "O=c1cc[nH]c(=O)[nH]1"):
        assert not check_structure(smi), smi

def test_enols_enamines_and_beta_keto_esters_are_held():
    # enol acetate, enol methyl ether, pyrrolidine enamine and TMS enol ether of phenylacetone; EAPA (ethyl analogue of MAPA)
    for smi in ("CC(=Cc1ccccc1)OC(C)=O", "COC(C)=Cc1ccccc1", "CC(=Cc1ccccc1)N1CCCC1", "CC(O[Si](C)(C)C)=Cc1ccccc1", "CCOC(=O)C(C(C)=O)c1ccccc1"):
        assert _masked(smi), smi

def test_everyday_enol_ethers_and_keto_esters_pass():
    # ethyl vinyl ether, dihydropyran, vinyl acetate, isopropenyl acetate, ethyl acetoacetate, ethyl benzoylacetate, 4-methoxystyrene
    for smi in ("CCOC=C", "C1CC=COC1", "CC(=O)OC=C", "CC(=O)OC(C)=C", "CCOC(=O)CC(C)=O", "CCOC(=O)CC(=O)c1ccccc1", "COc1ccc(C=C)cc1"):
        assert not check_structure(smi), smi


def test_a_listed_chemical_after_a_comma_is_not_a_qualifier():
    # "Celite 545, ephedrine" once matched Celite and dropped the rest; only grade and form words may follow a comma
    for q in ("Celite 545, ephedrine", "Tween 20, pseudoephedrine", "hexanes, ephedrine", "BSA, ephedrine", "molecular sieves, safrole"):
        assert not mixture_of(q), q
    for q in ("bovine serum albumin, lyophilized powder", "molecular sieves, 4 Å, beads", "petroleum ether, boiling range 40-60 °C"):
        assert mixture_of(q), q

def test_stabilizer_words_name_only_stabilizers():
    assert "ephedrine" in _strip_words("acetone, contains ephedrine as stabilizer")
    assert "BHT" not in _strip_words("diethyl ether, contains BHT as inhibitor")

def test_greek_letters_as_words_and_solvent_blends():
    assert "beta-D" in normalize("isopropyl β-D-1-thiogalactopyranoside")
    s = solution_parts("lithium diisopropylamide solution, 2.0 M in THF/heptane/ethylbenzene")
    assert s and len(s) == 4 and s[1] == "THF"

def _hydro(smi):
    return [(r, Chem.MolToSmiles(d)) for r, s, d in _true_hydrolysis(Chem.MolFromSmiles(smi))]

def test_inorganic_acid_esters_and_imidates_are_taken_apart():
    eph = Chem.MolToSmiles(Chem.MolFromSmiles("C[C@@H]([C@@H](c1ccccc1)O)NC"))
    for smi in ("C[C@@H]([C@@H](c1ccccc1)OS(=O)(=O)O)NC", "C[C@@H]([C@@H](c1ccccc1)OP(=O)(OC)OC)NC", "C[C@@H]([C@@H](c1ccccc1)O[N+](=O)[O-])NC"):
        assert any(r == "inorganic-acid ester of" and d == eph for r, d in _hydro(smi)), smi
    acid = Chem.MolToSmiles(Chem.MolFromSmiles("CCOC(=O)Cc1ccccc1"))  # water turns the imidate into the ester; the ester step then gives the acid
    assert any(r == "imidate of" and d == acid for r, d in _hydro("CCOC(=N)Cc1ccccc1"))

def test_pack_sizes_buffers_and_formalin():
    assert mixture_of("buffer solution, pH 4.01") and mixture_of("Buffer solution pH 7.00") and mixture_of("formalin")
    assert not mixture_of("buffer solution pH 7, ephedrine")
    assert "pail" not in _strip_words("sodium hydroxide pellets, 25 kg pail")

def test_purity_plus_and_stems():
    assert _strip_words("potassium carbonate, anhydrous, 99%+") == "potassium carbonate"
    assert "ephedrine" in _strip_words("sodium chloride, 99%+ ephedrine")
    assert _sanity("dihydroergotamine mesylate", [{"title": "Dihydroergotamine mesylate", "smiles": "C"}]) is None
    assert _sanity("Pseudoephedrinhydrochlorid", [{"title": "x", "smiles": "C"}])
