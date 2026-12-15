# JanAadhar election tracker

Public tracker for UP 2027, Punjab 2027 and Lok Sabha 2029, built on Election Commission of India results.

- `index.html` is the whole page.
- `seats.json` holds the seat list and past results.
- `public.json` holds the daily prediction, candidates, news highlights and trend graphs. It is replaced each morning.

Predictions come from news, scored per outlet against a fixed outlet list, and from YouTube videos and comments about each key seat. By default national news counts 32%, local news 48% and YouTube 20%. A seat with no YouTube data uses news only (national 40%, local 60%). Instagram, Facebook and X are not used yet. Each seat is shown as a range. These are estimates, not results.
