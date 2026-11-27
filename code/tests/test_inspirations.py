"""
Tests for the plain functions of the inspirations maintenance (osgl.maintenance.inspirations).
"""

import pytest

from osgl.maintenance import inspirations as maintenance


@pytest.mark.parametrize('name, url, expected', [
    ('Battle Zone', 'https://en.wikipedia.org/wiki/Battlezone_(1980_video_game)', '1980'),
    ('Battlezone (1980)', 'https://en.wikipedia.org/wiki/Battlezone_(1980_video_game)', None),
    ('Lemmings', 'https://en.wikipedia.org/wiki/Lemmings_(video_game)', None),
    ('Diablo', 'https://en.wikipedia.org/wiki/Diablo_(series)', None),
    ('Sid Meier\'s Pirates!', 'https://en.wikipedia.org/wiki/Sid_Meier%27s_Pirates!_(2004_video_game)', '2004'),
    ('Battle Zone', 'https://www.mobygames.com/game/battlezone_(1980)', None),
])
def test_find_year_mismatches(name, url, expected):
    """
    Only a year in the disambiguation of a Wikipedia link that is missing in the name is reported.
    """
    mismatches = maintenance.find_year_mismatches({name: {'Name': name, 'Media': [url]}})
    if expected is None:
        assert mismatches == []
    else:
        assert mismatches == [(name, url, expected)]


def test_find_year_mismatches_without_media():
    """
    Inspirations without Media field are not reported.
    """
    assert maintenance.find_year_mismatches({'Pong': {'Name': 'Pong', 'Inspired entries': ['X']}}) == []


def test_find_media_problems():
    """
    Malformed media links and variants of the same media link are reported per inspiration.
    """
    inspirations = {
        'Pong': {'Name': 'Pong', 'Media': ['https://en.wikipedia.org/wiki/Pong', 'http://en.wikipedia.org/wiki/Pong/']},
        'Tetris': {'Name': 'Tetris', 'Media': ['en.wikipedia.org/wiki/Tetris']},
        'Doom': {'Name': 'Doom', 'Media': ['https://en.wikipedia.org/wiki/Doom_(1993_video_game)']},
        'Elite': {'Name': 'Elite', 'Inspired entries': ['X']},
    }
    malformed, duplicates = maintenance.find_media_problems(inspirations)
    assert malformed == [('Tetris', 'en.wikipedia.org/wiki/Tetris')]
    assert duplicates == [('Pong', ['https://en.wikipedia.org/wiki/Pong', 'http://en.wikipedia.org/wiki/Pong/'])]


def test_fix_wikipedia_redirects():
    """
    Only plain redirects are replaced (in place, keeping the order and a section), other results stay unchanged.
    """
    from osgl.external.wikipedia import WikipediaResult
    old = 'https://en.wikipedia.org/wiki/Old_name#Legacy'
    merged = 'https://en.wikipedia.org/wiki/Merged_game'
    other = 'https://www.mobygames.com/game/old-name'
    inspirations = {
        'Old name': {'Name': 'Old name', 'Media': [other, old]},
        'Merged game': {'Name': 'Merged game', 'Media': [merged]},
        'Pong': {'Name': 'Pong', 'Inspired entries': ['X']},
    }
    checked = {old: ('en', WikipediaResult('redirect', 'New name')),
               merged: ('en', WikipediaResult('section redirect', 'Series', 'Merged game'))}
    fixed = maintenance.fix_wikipedia_redirects(inspirations, checked)
    new = 'https://en.wikipedia.org/wiki/New_name#Legacy'
    assert fixed == [('Old name', old, new)]
    assert inspirations['Old name']['Media'] == [other, new]
    assert inspirations['Merged game']['Media'] == [merged]
