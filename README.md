# JanAadhar election tracker

Public tracker for UP 2027, Punjab 2027 and Lok Sabha 2029, built on Election Commission of India results.

- `index.html` is the whole page.
- `seats.json` holds the seat list and past results.
- `maps/` holds simplified seat shapes for the UP, Punjab and Lok Sabha maps.
- `public.json` holds the daily prediction, candidates, news highlights, trend graphs and a summary of which issues are in the news. It is replaced each morning.
- `polls.json` holds published opinion polls read each morning from Wikipedia by `wiki/polls.py` (`.github/workflows/polls.yml`). Polls with no sample size, linked to a party, or that are polls of polls are flagged.

Predictions come from news, scored per outlet against a fixed outlet list, and from YouTube videos and comments about each key seat. By default national news counts 32%, local news 48% and YouTube 20%. A seat with no YouTube data uses news only (national 40%, local 60%). Instagram, Facebook and X are not used yet. Each seat is shown as a range. These are estimates, not results. Issue counts show what the news covered, not what voters care about most, and never change a seat's score.


Map boundaries: [DataMeet Community Maps Project](https://projects.datameet.org/maps/). Assembly constituencies ([source](https://github.com/datameet/maps/tree/master/assembly-constituencies)) are shared under [CC BY 2.5 India](http://creativecommons.org/licenses/by/2.5/in/); the simplified parliamentary constituencies by Arun Ganesh ([source](https://github.com/datameet/maps/tree/master/parliamentary-constituencies)) under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/). Shapes here are simplified versions of those files.

Opinion poll tables: from English Wikipedia articles on the 2027 Uttar Pradesh and Punjab Legislative Assembly elections and on opinion polling for the next Indian general election, shared under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). Rows are copied as published, with flags added.
