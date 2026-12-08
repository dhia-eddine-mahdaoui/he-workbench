let
    ExpectedRelease = __EXPECTED_RELEASE__,
    Expected = #table(
        type table [academic_year = text, study_level = text, expected_status = text, expected_value = nullable number],
        {__METRICS__}
    ),
    Source = Enrolments,
    LoadedRelease = Source[release_id]{0},
    Joined = Table.NestedJoin(
        Expected, {"academic_year", "study_level"},
        Source, {"academic_year", "study_level"},
        "observations", JoinKind.LeftOuter
    ),
    Result = Table.AddColumn(
        Joined, "result",
        each if LoadedRelease <> ExpectedRelease then "Different release"
             else if Table.RowCount([observations]) = 0 then "Missing observation"
             else if Table.RowCount([observations]) > 1 then "Duplicate observation"
             else if [observations]{0}[observation_status] <> [expected_status] then "Status differs"
             else if [observations]{0}[value] <> [expected_value] then "Value differs"
             else "Matches",
        type text
    ),
    Actual = Table.AddColumn(
        Result, "actual_value",
        each if Table.RowCount([observations]) = 1 then [observations]{0}[value] else null,
        Int64.Type
    ),
    WithRelease = Table.AddColumn(Actual, "loaded_release", each LoadedRelease, type text),
    Final = Table.TransformColumnTypes(
        Table.RemoveColumns(WithRelease, {"observations"}), {{"expected_value", Int64.Type}}, "en-GB"
    )
in
    Final
