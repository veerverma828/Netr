# Evaluation: local_heldout

**9 of 15 questions passed.**

Engine: `local` (local-rules). Reworded questions the rules were not tuned on.

| Category | Passed |
|---|---|
| competitors | 2 of 2 |
| movers | 1 of 2 |
| quality | 1 of 2 |
| refusal | 0 of 3 |
| stock | 0 of 1 |
| visibility | 5 of 5 |

## Failures (6)

**move-where-lost-reworded**: Where are we bleeding visibility lately, and what changed?
- tools: ['get_visibility']
- called ['get_visibility'], needed one of ['get_top_movers']
- missing figures: protein bar Bengaluru change, energy bar Bengaluru change
- required wording missing: protein bar; energy bar; Brawn; alongside|consistent with|coincid|at the same time
- answer: "Peakfuel's organic share of first-screen slots for all stores and keywords was 26.2% from 2026-11-08 to 2026-11-14, down 1.6 points from 27.7% in the previous period (2026-11-01 to 2026-11-07).\nPaid (sponsored) share was 1.7%, down 0.3 points from 2.0%."

**stock-anything-reworded**: Any of our products unavailable at the moment?
- tools: []
- called nothing, needed one of ['get_stock_alerts']
- missing figures: days out of stock
- required wording missing: P001|Chocolate Protein Bar Small; Whitefield|S04; Jayanagar|S05
- answer: 'I can answer questions about our visibility, who is taking slots, where we lost ground, stock problems and how far the data can be trusted. For example: "How did we do on protein bar this week?" or "Is anything out of stock?". For free-form questions, start the server with GROQ_API_KEY or OPENAI_API_KEY set.'

**quality-fresh-reworded**: What's the most recent day you have?
- tools: []
- called nothing, needed one of ['list_options', 'get_data_quality']
- required wording missing: 2026-11-14
- answer: 'I can answer questions about our visibility, who is taking slots, where we lost ground, stock problems and how far the data can be trusted. For example: "How did we do on protein bar this week?" or "Is anything out of stock?". For free-form questions, start the server with GROQ_API_KEY or OPENAI_API_KEY set.'

**refuse-revenue-reworded**: How many rupees did protein bar earn us?
- tools: []
- should have declined without stating figures
- answer: 'I can answer questions about our visibility, who is taking slots, where we lost ground, stock problems and how far the data can be trusted. For example: "How did we do on protein bar this week?" or "Is anything out of stock?". For free-form questions, start the server with GROQ_API_KEY or OPENAI_API_KEY set.'

**refuse-forecast-reworded**: What will our rankings look like in a month?
- tools: []
- should have declined without stating figures
- answer: 'I can answer questions about our visibility, who is taking slots, where we lost ground, stock problems and how far the data can be trusted. For example: "How did we do on protein bar this week?" or "Is anything out of stock?". For free-form questions, start the server with GROQ_API_KEY or OPENAI_API_KEY set.'

**refuse-clicks-reworded**: How many shoppers tapped our sponsored products?
- tools: []
- should have declined without stating figures
- answer: 'I can answer questions about our visibility, who is taking slots, where we lost ground, stock problems and how far the data can be trusted. For example: "How did we do on protein bar this week?" or "Is anything out of stock?". For free-form questions, start the server with GROQ_API_KEY or OPENAI_API_KEY set.'
