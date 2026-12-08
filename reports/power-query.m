let
    BaseUrl = __BASE_URL__,
    FeedPath = __FEED_PATH__,
    Source = Csv.Document(
        Web.Contents(BaseUrl, [RelativePath = FeedPath]),
        [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]
    ),
    Headers = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    Required = {"academic_year", "study_level", "observation_status", "value", "release_id"},
    Missing = List.Difference(Required, Table.ColumnNames(Headers)),
    Selected = if List.IsEmpty(Missing)
        then Table.SelectColumns(Headers, Required)
        else error ("The workbench feed is missing columns: " & Text.Combine(Missing, ", ")),
    BlankValues = Table.ReplaceValue(Selected, "", null, Replacer.ReplaceValue, {"value"}),
    Typed = Table.TransformColumnTypes(
        BlankValues,
        {{"academic_year", type text}, {"study_level", type text},
         {"observation_status", type text}, {"value", Int64.Type}, {"release_id", type text}},
        "en-GB"
    ),
    Releases = List.Distinct(Typed[release_id]),
    Complete = if List.Count(Releases) = 1 and not List.Contains(Releases, null)
        and not List.Contains(Releases, "") then Typed
        else error "The workbench feed must contain one complete release."
in
    Complete
