# NFL: an Out left over from last week is Questionable, projected as playing, until there is news

Owner decision, 2026-12-21. Sleeper leaves last week's Out on a player when the new week starts, so early in the week he projected 0 and his teammates took his work, though nobody had said he would miss the new game.

- A player listed **Out** (not IR, PUP, suspended, inactive roster or Doubtful) whose latest Sleeper news (`news_updated`) is older than the start of the week shows as **Questionable** and is projected **as if he plays** (x1, not the usual Questionable x0.85).
- The week starts the Tuesday before its first kickoff, 09:00 UTC (4-5 am ET, after Monday night).
- **News** = Sleeper changes his status, or posts anything new about him after the week started. From then on Sleeper's status counts as given: still Out = 0. Sleeper gives only the time of the news, not what it says.
- An Out without a news time stays Out: its age is unknown.
- Applies to every position (offense, K, LB/DB) and to healthy scratches ("Coach's Decision") too.

Rule in `fp/injuries.py`, worked out when read; the `injuries` table keeps Sleeper's own status.

Limits: Sleeper has no "out for season" flag besides IR, so a player who is done for the year but not on IR yet is carried until news. An early "still out" news item on a Wednesday ends the carry, even if he may yet play. Not backtested: we have no stored history of news times.
