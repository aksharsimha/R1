# Akshar's task T2 is done: news on the Education side

**Task:** "News in the education side, lighter limits than the pro side."
**Status:** built, tested and reviewed on 22 December 2026. It is separate from TOM and the R2 update.

## What learners get

A new **📰 Market News** page in the Education sidebar, below Knowledge Library.

- Seven topics: Markets, Economy, Results, IPOs, Commodities, World and Funds. Headlines are from the last 3 days.
- Opening a story shows the market words in the headline in plain English, why that kind of news matters, a question to
  think about, and a link to the full story.
- Trading tips and price predictions are filtered out, because QUEST never tells a user what to trade.

## The limits

| | Professional side | Education side |
|---|---|---|
| Cost | News pass: 1,500 coins for 30 days | Free |
| Without a pass | Page is locked | 10 different stories a day |
| With a pass | Full access | No daily limit |

Reopening a story on the same day is free. The count resets at midnight, India time. To change the limit, edit
`FREE_STORIES_PER_DAY` in `edu_news.py`.

## Files

| File | What it does |
|---|---|
| `edu_news.py` | Topics, lessons, word meanings, tip filter and the daily limit |
| `quest_app/tabs/edu_news.py` | The page |
| `quest_app/main.py` | 8 added lines: the menu entry and the page link |
| `tests/test_edu_news.py` | 25 tests |

## Review

Two review agents checked the work: one the code, one the lessons and the tip filter. The code reviewer then checked the
fixes.

| Found | Result |
|---|---|
| Another learner's News pass could be applied by mistake in a rare overlap | Fixed |
| During a news outage, learners waited in a queue | Fixed: one shared wait, then a one-minute pause |
| All demo visitors shared one daily limit | Fixed |
| Some stock-pick headlines got through, and some real news was blocked | Fixed for every example found |
| One site reposted months-old results as new | Fixed: site skipped, and at most 2 stories per source |
| Some word meanings were wrong, such as Nifty 500 shown as Nifty 50 | Fixed |
| Very long headlines could slow the page | Fixed |

**Tests:** all 25 new tests and all 55 existing tests pass. The page was also used in the real app with live headlines and an
offline test account: opening stories, stopping at 10, refreshing, switching sides and phone size. The professional News
page is still locked without a pass.

## Good to know

- The tip filter works on words, so an unusual tip can still slip through, and a real story is sometimes hidden.
- Headlines come from Google News' free feed, which is unofficial and could change. If it stops, the page says so.
- The app doesn't reopen on Market News after a new login. That needs a line in `edu_db.py` that R2 also changes.
- **Older problem, not fixed here:** `edu_db.py` keeps one shared "current user" setting. If two people use the app at the
  same moment, other Education pages could save one learner's progress into the other's file. This page avoids it.

Run the tests with `python -m unittest tests.test_edu_news`.
