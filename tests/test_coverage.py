from misinfo.coverage import coverage_rows, term_pattern


def test_hashtag_matches_whole_tag_any_case():
    pattern = term_pattern("#vaccines")
    assert pattern.search("Read this #Vaccines, now")
    assert pattern.search("#vaccines")
    assert not pattern.search("#vaccinesafety is a tag")
    assert not pattern.search("vaccines without the hash")
    assert not pattern.search("##vaccines")


def test_keyword_matches_whole_word():
    pattern = term_pattern("jab")
    assert pattern.search("the jab!")
    assert not pattern.search("jabbed")
    assert term_pattern('"died suddenly"').search("He Died Suddenly.")


def test_coverage_rows_counts_posts_accounts_and_sample():
    posts = [
        (1, "#vaccines are safe"),
        (1, "more #VACCINES"),
        (2, "#vaccines and #clotshot"),
        (3, None),                       # image-only post
        (3, "nothing relevant"),
    ]
    sample = {"#vaccines": [1, 1, 1, 4], "#clotshot": [5]}
    rows = coverage_rows(["#vaccines", "#clotshot", "#VAERS"],
                         {"#vaccines": 300, "#clotshot": 10}, posts, sample)
    vaccines, clotshot, vaers = rows

    assert vaccines["ours"] == 3 and vaccines["our_accounts"] == 2
    assert vaccines["share"] == 3 / 300
    assert (vaccines["sample_posts"], vaccines["sample_accounts"],
            vaccines["top_account_posts"]) == (4, 2, 3)

    assert clotshot["ours"] == 1 and clotshot["share"] == 0.1

    assert vaers["year_posts"] is None and vaers["share"] is None   # never counted
    assert vaers["sample_posts"] == 0 and vaers["top_account_posts"] == 0


def test_volume_lookup_ignores_case():
    rows = coverage_rows(["#VAERS"], {"#vaers": 50}, [(1, "#vaers")], {})
    assert rows[0]["year_posts"] == 50 and rows[0]["ours"] == 1
