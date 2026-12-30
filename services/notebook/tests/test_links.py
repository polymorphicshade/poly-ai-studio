import pytest

from notebook.links import links, renamed

TEXT = """[[Ideas]], [[ideas#Later|for later]] and [the plan](The%20plan.md#Part%201 "a title"), [too](<The plan.md>), [web](https://example.com/Ideas.md), [other](folder/Ideas.md)
`[[Not this]]`
```md
[[Nor this]]
```
[[Last]]"""


def test_links():
    assert sorted(links(TEXT)) == ["Ideas", "Last", "The plan"]
    assert links("| [[Ideas\\|these]] |") == ["Ideas"] and renamed("| [[Ideas\\|these]] |", "ideas", "New") == "| [[New\\|these]] |"
    assert links("[[]] [[a\nb]] [x](y) [x](y.txt)") == []


def test_renamed():
    out = renamed(TEXT, "Ideas", "Good (ideas)")
    assert "[[Good (ideas)]], [[Good (ideas)#Later|for later]]" in out and "example.com/Ideas.md" in out and "folder/Ideas.md" in out
    out = renamed(TEXT, "the plan", "50% done")
    assert '(50%25%20done.md#Part%201 "a title"), [too](50%25%20done.md)' in out
    assert renamed(TEXT, "Not this", "x") == TEXT and renamed(TEXT, "Nor this", "x") == TEXT


@pytest.mark.parametrize("new", ["a & b", "Äpfel (rot)", "50% + 1"])
def test_a_renamed_link_leads_to_the_new_page(new):
    assert links(renamed("[x](Old.md) ", "old", new)) == [new] and links(renamed("[[old]]", "old", new)) == [new]
