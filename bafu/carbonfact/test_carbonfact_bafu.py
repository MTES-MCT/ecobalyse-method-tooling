# /// script
# requires-python = ">=3.12"
# dependencies = ["pyvolca[plot]>=0.16", "openpyxl"]
# ///
"""Self-check of the mapping reader, of who decides a supplier, of how several workbooks make one database,
of how two versions pair and of what a merge keeps: no engine, no network.

    uv run test_carbonfact_bafu.py
"""

import tempfile
from pathlib import Path
from types import SimpleNamespace

import openpyxl

import carbonfact_bafu as cf

KETTLE = "electric kettle {GLO}| market for electric kettle"


def workbook(header: list, *rows: list) -> Path:
    """A one-sheet expert workbook, its header on row 2 as some editions put it."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Matching Full"
    ws.append(["a title above the table"])
    for row in (header, *rows):
        ws.append(row)
    path = Path(tempfile.mkdtemp()) / "mapping.xlsx"
    wb.save(path)
    return path


def test_columns_found_by_header() -> None:
    """A column added before BAFU's (the « bis » of 28 October) must not shift what is read,
    the ecoinvent "Geography" on the left must not be taken for BAFU's, and capitals in a title do not matter."""
    path = workbook(
        ["EI 3.11 dataset", "Identifiant", "Geography", "EI Unit", "bis", "BAFU Name", "Geography", "Unit", "Conversion"],
        [KETTLE, "", "GLO", "unit", 0, "Convector radiator", "CH", "kg", 1.5],
        ["dryer {GLO}| market for dryer", "", "GLO", "unit", 0, "Dryer", "#N/A", "", ""],
    )
    found = dict(cf.read_workbook_mapping(path))
    assert found[("market for electric kettle", "electric kettle", "GLO")] == cf.Target("Convector radiator", "CH", "kg", 1.5)
    assert found[("market for dryer", "dryer", "GLO")] is None, "a #N/A place names no BAFU process"


def test_two_candidate_columns_stop() -> None:
    """Two « BAFU Name » columns: reading whichever comes first would be a silent guess."""
    path = workbook(["EI 3.11 dataset", "BAFU Name", "BAFU Name", "Geography", "unit", "conversion"])
    try:
        cf.read_workbook_mapping(path)
    except SystemExit as stop:
        assert "two columns 'BAFU Name'" in str(stop)
    else:
        raise AssertionError("a doubled column was read")


def test_mapping_wins() -> None:
    """The mapping decides where it names a BAFU process; a choice written in the
    script fills only what it leaves without one (#N/A)."""
    kettle = cf.Supplier("market for electric kettle", "electric kettle", "GLO", "unit")
    dryer = cf.Supplier("market for dryer", "dryer", "GLO", "unit")
    drying = cf.Target("Technical wood drying, infrastructure", "RER", "Item(s)", 1)
    mapping = {
        ("market for electric kettle", "electric kettle", "GLO"): {None},
        ("market for dryer", "dryer", "GLO"): {drying},
    }
    by_hand = cf.read_complement(cf.COMPLEMENT, "built-in")
    assert cf.resolve(kettle, {}, mapping, by_hand).target.name == "Convector radiator"
    assert cf.resolve(dryer, {}, mapping, by_hand).target == drying


def test_dummy_drops_the_line() -> None:
    """« Dummy » is the mapping's word for an ecoinvent inventory empty in practice: the line
    is dropped, so it scores nothing, and no choice written in the script stands in for it."""
    chloride = "magnesium chloride, from titanium sponge production"
    path = workbook(
        ["EI 3.11 dataset", "EI Unit", "BAFU Name", "Geography", "unit", "conversion"],
        [f"{chloride} {{GLO}}| market for {chloride}", "kg", "Dummy", "#N/A", "#N/A", "#N/A"],
    )
    found = dict(cf.read_workbook_mapping(path))
    key = (f"market for {chloride}", chloride, "GLO")
    assert found[key] is cf.DUMMY
    supplier = cf.Supplier(f"market for {chloride}", chloride, "GLO", "kg")
    by_hand = {(f"market for {chloride}", "GLO"): cf.Target("Magnesium sulphate, at plant", "RER", "", 1)}
    assert cf.resolve(supplier, {}, {key: {cf.DUMMY}}, by_hand).target is cf.DUMMY
    header = ["name", "amount", "reference product", "location", "unit", "categories", "type", "comment", "database"]
    block = [
        ["Activity", "Finishing"], header,
        ["finishing", 1, "finishing", "GLO", "kg", None, "production", None, "own"],
        [f"market for {chloride}", 0.2, chloride, "GLO", "kg", None, "technosphere", None, "ecoinvent-3.12"],
        ["market for tap water", 3, "tap water", "GLO", "kg", None, "technosphere", None, "ecoinvent-3.12"],
    ]
    (kept,) = cf.by_activity([block], frozenset({(f"market for {chloride}", "GLO")}))
    assert [row[0] for row in kept] == ["Activity", "name", "finishing", "market for tap water"]


def test_new_in_312() -> None:
    """A 3.12 dataset with no 3.11 predecessor is said so, not looked up under its own name."""
    s = cf.Supplier("market for something new", "something new", "GLO", "kg")
    back = {("market for something new", "something new", "GLO"): set()}
    assert cf.from_mapping(s, back, {}).status == "new in ecoinvent 3.12, no 3.11 dataset to map from"


def test_pairing_by_name_product_place() -> None:
    """Two versions pair activity by activity; what one side lacks is set apart, and a
    reference written in another unit stops the run, since a score is per one reference unit."""
    dye = ("Fabric dyeing", "dyed fabric", "GLO")
    left = {dye: {"unit": "kg", "Climate change": 2.0}, ("Only here", "x", "GLO"): {"unit": "kg", "Climate change": 1.0}}
    right = {dye: {"unit": "kg", "Climate change": 1.0}}
    l, r, only_left, only_right = cf.paired(left, right)
    assert (l, r) == ({dye: {"Climate change": 2.0}}, {dye: {"Climate change": 1.0}})
    assert (only_left, only_right) == ([("Only here", "x", "GLO")], [])
    try:
        cf.paired(left, {dye: {"unit": "m2", "Climate change": 1.0}})
    except SystemExit as stop:
        assert "different units" in str(stop)
    else:
        raise AssertionError("two units were compared")


def test_widest_gaps_every_category() -> None:
    """The widest gaps are ranked across every category, either way: ÷4 on water outranks ×3
    on climate, and an activity at zero on one side cannot be ranked by a ratio, and is counted as unranked."""
    a, b = ("Dyeing", "x", "GLO"), ("Printing", "y", "GLO")
    left = {a: {"Climate change": 1.0, "Water use": 4.0}, b: {"Climate change": 0.0, "Water use": 1.0}}
    right = {a: {"Climate change": 3.0, "Water use": 1.0}, b: {"Climate change": 5.0, "Water use": 1.1}}
    gaps = [p.label.split() for p in cf.widest_gaps(left, right, 2)]
    assert gaps == [["Water", "use", "Dyeing", "{GLO}"], ["Climate", "change", "Dyeing", "{GLO}"]], gaps
    assert (cf.unranked(left, right, "Climate change"), cf.unranked(left, right, "Water use")) == (1, 0)


def test_built_in_renames() -> None:
    """Without the correspondence file, the polypropylene market 3.12 splits by region is
    still read as the 3.11 one for the world, the only one the mapping knows."""
    rer = cf.Supplier("market for polypropylene, granulate", "", "RER", "kg")
    granulate = cf.Target("Polypropylene, granulate, at plant", "RER", "kg", 1)
    mapping = {("market for polypropylene, granulate", "polypropylene, granulate", "GLO"): {granulate}}
    assert cf.from_mapping(rer, cf.read_correspondence(None), mapping).target == granulate
    assert cf.from_mapping(rer, {}, mapping).target is None, "the check proves nothing"


def test_market_found_whatever_its_product_is_called() -> None:
    """ecoinvent calls a product « transport, freight train », the mapping « transport, freight, train, fleet average »:
    one market, one product, so it is found. A production can make several, so there nothing is guessed."""
    rail = cf.Target("Transport, freight, rail", "RER", "t*km", 1)
    for activity, found in (("market for transport, freight, train", rail), ("transport production", None)):
        mapping = {(activity, "transport, freight, train, fleet average", "RoW"): {rail}, (activity, "", "RoW"): {rail}}
        assert cf.from_mapping(cf.Supplier(activity, "transport, freight train", "RoW", "tkm"), {}, mapping).target == found


def test_incineration_named_without_its_waste() -> None:
    """An incineration also makes electricity and heat: named without a product, it is the treatment of its waste,
    in the mapping and in the reference amount, which carries the sign (-1 kg of waste, +1 MJ of heat)."""
    activity, waste, heat = "treatment of waste textile, soiled, municipal incineration", "waste textile, soiled", "heat, for reuse"
    disposal, from_waste = cf.Target("Disposal, textiles, soiled", "CH", "kg", 1), cf.Target("Heat from waste", "CH", "MJ", 1)
    mapping = {(activity, waste, "GLO"): {disposal}, (activity, heat, "GLO"): {from_waste}, (activity, "", "GLO"): {disposal, from_waste}}
    row = cf.Supplier(activity, "", "GLO", "kilogram")
    assert cf.from_mapping(row, {}, mapping).target is None, "the check proves nothing"
    named = cf.with_waste(row, set(mapping))
    assert cf.from_mapping(named, {}, mapping).target == disposal
    made = [SimpleNamespace(product_name=heat, product_amount=1.0), SimpleNamespace(product_name=waste, product_amount=-1.0)]
    ecoinvent = SimpleNamespace(search_activities=lambda **_: made)
    assert cf.reference_amount(ecoinvent, named) == -1.0
    assert cf.reference_amount(ecoinvent, row) == -1.0, "a waste the mapping lacks, its BAFU process chosen by hand"
    assert cf.reference_amount(ecoinvent, cf.replace(named, product="electricity")) is None


def test_workbooks_that_call_one_another() -> None:
    """Printing calls an ink of its own and a dye of dyeing, each under another product than the one declared: given
    together they make one database whose lines name the declared products; printing alone stops, naming dyeing."""
    header = ["name", "amount", "reference product", "location", "unit", "type", "database"]

    def activity(name: str, product: str, database: str, *inputs: list) -> list:
        made = [name, 1, name.lower(), "GLO", "kg", "production", database]
        return [["Activity", name], ["reference product", product], ["location", "GLO"], ["Exchanges"], header, made, *inputs]

    acid = activity("Acid dye, production", "acid dyes", "Dyeing")
    ink = activity("Ink, production", "Ink", "Printing", ["Acid dye, production", 0.1, "acid dye, production", "GLO", "kg", "technosphere", "Dyeing"])
    fabric = activity("Printing, fabric", "printed fabric", "Printing", ["Ink, production", 0.05, None, "GLO", "kg", "technosphere", "Printing"],
                      ["market for tap water", 3, "tap water", "GLO", "kg", "technosphere", "ecoinvent-3.12-cutoff"])
    dyeing, printing = ("dyeing.xlsx", "Dyeing", [acid]), ("printing.xlsx", "Printing", [ink, fabric])
    lines = [(f["reference product"], f["database"]) for block in cf.gathered([dyeing, printing], "one") for f, _, _ in cf.exchanges(block)]
    assert lines == [("acid dyes", "one"), ("Ink", "one"), ("acid dyes", "one"), ("printed fabric", "one"), ("Ink", "one"),
                     ("tap water", "ecoinvent-3.12-cutoff")], lines
    try:
        cf.gathered([printing], "Printing")
    except SystemExit as stop:
        assert "printing.xlsx takes 1 inputs from Dyeing" in str(stop)
    else:
        raise AssertionError("a supplier in a workbook not given went unsaid")
    # the Database row and the lines can name one database two ways: still its own
    (alone,) = cf.gathered([("dyeing.xlsx", "Dyeing workbook", [acid])], "Dyeing workbook")
    assert [f["database"] for f, _, _ in cf.exchanges(alone)] == ["Dyeing workbook"]
    own = activity("Fabric dyeing", "dyed fabric", "Dyeing", ["Acid dye, production", 0.1, "acid dyes", "GLO", "kg", "technosphere", "Dyeing"])
    assert {f["database"] for block in cf.gathered([("dyeing.xlsx", "Dyeing workbook", [acid, own])], "one") for f, _, _ in cf.exchanges(block)} == {"one"}


def test_conversion_left_to_the_unit_table() -> None:
    """kWh to MJ the unit table converts itself, so the mapping's factor is left out. Urea « as N » is kg for kg,
    cold per heat is megajoule for MJ (one size, two names), a piece to kg is two measures: the factor is sent."""
    units = {"kg": cf.UnitDefinition("mass", 1.0), "kWh": cf.UnitDefinition("energy", 3.6), "MJ": cf.UnitDefinition("energy", 1.0),
             "megajoule": cf.UnitDefinition("energy", 1.0), "mJ": cf.UnitDefinition("energy", 1e-9), "p": cf.UnitDefinition("count", 1.0)}
    assert cf.table_converts("kWh", "MJ", units)
    assert cf.table_converts("kwh", "MJ", units), "read in another case as the engine reads it"
    assert not cf.table_converts("kg", "kg", units)
    assert not cf.table_converts("megajoule", "MJ", units)
    assert not cf.table_converts("p", "kg", units)
    assert not cf.table_converts("mj", "kWh", units), "MJ or mJ: the engine guesses neither"


def dye(heat: list, amount: float) -> list:
    """A dye as the engine writes it in Brightway, its heat line given."""
    header = ["name", "amount", "reference product", "location", "unit", "categories", "type", "comment", "database"]
    return [
        ["Activity", "Azo dyes production"], ["reference product", "azo dyes"], ["location", "GLO"], ["Exchanges"], header,
        ["azo dyes", 1, "azo dyes", "GLO", "kg", None, "production", None, "own"],
        ["Tap water, at user", amount, "Tap water, at user", "RER", "kg", None, "technosphere", None, "bafu"],
        heat,
    ]


def test_merge_keeps_a_shared_activity_once() -> None:
    """Two steps copy one dye: kept once, even when one step was read back from ecoSpold 2, which
    names a line within the database by its product, with no place. Written two ways, it stops."""
    heat = ["Heat, for textile processes, production mix", 12.6, "heat, for textile processes", "GLO", "MJ", None, "technosphere", None, "own"]
    from_ecospold2 = ["heat, for textile processes", 12.6, "heat, for textile processes", None, "MJ", None, "technosphere", None, "own"]
    from_ecospold2_dye = dye(from_ecospold2, 0.5)
    from_ecospold2_dye[5][3] = None
    assert cf.merged("own", [("dyeing", [dye(heat, 0.5)]), ("printing", [from_ecospold2_dye])]) == [dye(heat, 0.5)]
    coal = ["Heat, production mix, coal", 12.6, "heat, for textile processes", "GLO", "MJ", None, "technosphere", None, "own"]
    for other in (dye(heat, 0.6), dye(coal, 0.5)):  # another amount, another maker of the same heat
        try:
            cf.merged("own", [("dyeing", [dye(heat, 0.5)]), ("printing", [other])])
        except SystemExit as stop:
            assert "written differently in dyeing and printing" in str(stop)
        else:
            raise AssertionError("two versions of one dye were merged")



def test_merge_stops_on_ecospold1_beside_another_format() -> None:
    """ecoSpold 1 loses the product's name: beside another format, a shared dye would be kept twice, so the merge
    stops. All in ecoSpold 1, it is kept once."""
    heat = ["Heat, for textile processes, production mix", 12.6, "heat, for textile processes", "GLO", "MJ", None, "technosphere", None, "own"]
    from_ecospold1 = dye(heat, 0.5)
    from_ecospold1[1][1] = from_ecospold1[5][0] = from_ecospold1[5][2] = "Azo dyes production"
    assert cf.merged("own", [("dyeing", [from_ecospold1]), ("printing", [from_ecospold1])]) == [from_ecospold1]
    for bases in ([("dyeing", [dye(heat, 0.5)]), ("printing", [from_ecospold1])], [("printing", [from_ecospold1]), ("dyeing", [dye(heat, 0.5)])]):
        try:
            cf.merged("own", bases)
        except SystemExit as stop:
            assert "give every database in ecoSpold 1, or none" in str(stop)
        else:
            raise AssertionError("one dye was kept twice")


def test_merge_points_each_export_at_the_merged_name() -> None:
    """Each step's export names its own database: its lines to itself take the merged name, its lines to BAFU stay."""
    heat = ["Heat, for textile processes, production mix", 12.6, "heat, for textile processes", "GLO", "MJ", None, "technosphere", None, "own"]
    [renamed] = cf.owned_by("merged", "own", [dye(heat, 0.5)])
    assert [f["database"] for f, _, _ in cf.exchanges(renamed)] == ["merged", "bafu", "merged"]


def test_bafu_named_in_either_format() -> None:
    """The mapping names BAFU as its ecoSpold 1 archive does; Ecobalyse's BAFU is the SimaPro export,
    where the same product carries its place and « U »: a relink tries both, or finds nothing there."""
    tap = cf.Target("Tap water, at user", "CH", "kg", 1)
    assert cf.bafu_spellings(tap) == ("Tap water, at user", "Tap water, at user {CH} U")


def test_bafu_v1_or_v2() -> None:
    """The mapping's v1 name is taken where BAFU has it, its v2 name only where it has not; a
    product neither names stays unfound, so the relink stops on it rather than guess."""
    v1, v2 = "Bromine, at plant", "xxx Bromine, at plant"

    class Bafu:
        def __init__(self, *products: str) -> None:
            self.products = products

        def search_activities(self, product: str, geo: str, exact: bool) -> list:
            return [SimpleNamespace(product_name=p) for p in self.products if p == product and geo == "RER"]

    bromine = cf.Target(v1, "RER", "kg", 1)
    assert cf.bafu_process(Bafu(v1), bromine).product_name == v1
    assert cf.bafu_process(Bafu(v2), bromine).product_name == v2
    assert cf.bafu_process(Bafu(f"{v2} {{RER}} U"), bromine).product_name == f"{v2} {{RER}} U", "the SimaPro export of the v2"
    assert cf.bafu_process(Bafu(v1, v2), bromine).product_name == v1
    assert cf.bafu_process(Bafu("Chlorine, at plant"), bromine) is None


if __name__ == "__main__":
    for name, check in list(globals().items()):
        if name.startswith("test_"):
            check()
            print(f"ok  {name}")
