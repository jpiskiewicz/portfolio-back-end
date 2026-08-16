from posts import hash_name, pastel_from_name


def test_matches_typescript_vectors():
    assert hash_name("svelte") == 2134215128
    assert pastel_from_name("svelte") == "75d182"
    assert pastel_from_name("Svelte") == "75d182"
    assert pastel_from_name("python") == "92c671"
    assert pastel_from_name("blog") == "cfcd63"
