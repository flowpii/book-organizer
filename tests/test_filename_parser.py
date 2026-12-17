# -*- coding: utf-8 -*-
import pytest

from book_organizer.filename_parser import parse_filename


@pytest.mark.parametrize(
    "filename,title,author",
    [
        ("活着 - 余华.epub", "活着", "余华"),
        ("活着_余华.azw3", "活着", "余华"),
        ("活着-余华.pdf", "活着", "余华"),
        ("《活着》余华.pdf", "活着", "余华"),
        ("《活着》 余华.epub", "活着", "余华"),
        ("活着（余华）.epub", "活着", "余华"),
        ("活着 (余华).epub", "活着", "余华"),
        ("[余华] 活着.epub", "活着", "余华"),
        ("【余华】活着.epub", "活着", "余华"),
        ("余华 著 活着.epub", "活着", "余华"),
        ("活着 余华 著.epub", "活着", "余华"),
        ("余华著活着.epub", "活着", "余华"),
        ("三体 刘慈欣.epub", "三体", "刘慈欣"),
        ("小王子 圣埃克苏佩里.epub", "小王子", "圣埃克苏佩里"),
        ("人类简史：从动物到上帝 (尤瓦尔·赫拉利).epub", "人类简史：从动物到上帝", "尤瓦尔·赫拉利"),
        ("百年孤独（加西亚·马尔克斯）.azw3", "百年孤独", "加西亚·马尔克斯"),
        ("[美] 埃里克·马瑟斯 - Python编程：从入门到实践（第2版）.epub",
         "Python编程：从入门到实践（第2版）", "埃里克·马瑟斯"),
        ("[英] 乔治·奥威尔 - 1984.epub", "1984", "乔治·奥威尔"),
        ("Python编程：从入门到实践 - 埃里克·马瑟斯.epub",
         "Python编程：从入门到实践", "埃里克·马瑟斯"),
        ("Sapiens - Yuval Noah Harari.epub", "Sapiens", "Yuval Noah Harari"),
        ("The Great Gatsby - F. Scott Fitzgerald.epub", "The Great Gatsby", "F. Scott Fitzgerald"),
        ("F. Scott Fitzgerald - The Great Gatsby.epub", "The Great Gatsby", "F. Scott Fitzgerald"),
        ("深入理解计算机系统（原书第3版）.pdf", "深入理解计算机系统（原书第3版）", None),
        ("算法导论 (原书第3版).pdf", "算法导论 (原书第3版)", None),
        ("人类简史 从动物到上帝.epub", "人类简史 从动物到上帝", None),
        ("小王子（法）.epub", "小王子", None),
    ],
)
def test_parse_title_and_author(filename, title, author):
    parsed = parse_filename(filename)
    assert parsed.title == title
    assert parsed.author == author
    assert parsed.isbn is None


@pytest.mark.parametrize(
    "filename,isbn,title",
    [
        ("9787506365437.epub", "9787506365437", ""),
        ("活着 - 978-7-5063-6543-7.epub", "9787506365437", "活着"),
        ("9787506365437 (z-lib.org).epub", "9787506365437", ""),
        ("0-306-40615-2.pdf", "0306406152", ""),
    ],
)
def test_parse_isbn(filename, isbn, title):
    parsed = parse_filename(filename)
    assert parsed.isbn == isbn
    assert parsed.title == title


def test_invalid_isbn_is_ignored():
    parsed = parse_filename("9787506365438.epub")  # 校验位错误
    assert parsed.isbn is None
    assert parsed.title == "9787506365438"


@pytest.mark.parametrize(
    "filename,title,author",
    [
        ("活着 - 余华 (z-lib.org).epub", "活着", "余华"),
        ("[z-lib.org] 活着 - 余华.epub", "活着", "余华"),
        ("www.example.com - 活着 - 余华.epub", "活着", "余华"),
        ("活着 - 余华 [EPUB].epub", "活着", "余华"),
        ("活着 - 余华（精校版）.epub", "活着", "余华"),
        ("活着 - 余华_完整版.epub", "活着", "余华"),
        ("三体 (1).epub", "三体", None),
        ("三体 刘慈欣 - 精校版.epub", "三体", "刘慈欣"),
        ("活着 - 余华_z_lib.epub", "活着", "余华"),
    ],
)
def test_strip_download_noise(filename, title, author):
    parsed = parse_filename(filename)
    assert parsed.title == title
    assert parsed.author == author


def test_edition_brackets_are_kept():
    parsed = parse_filename("深入理解计算机系统（原书第3版）.pdf")
    assert "第3版" in parsed.title
    assert parsed.author is None


def test_noise_only_filename():
    parsed = parse_filename("(z-lib.org).epub")
    assert parsed.title == ""
    assert parsed.author is None
    assert parsed.clean_stem == ""
