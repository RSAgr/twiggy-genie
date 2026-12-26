# Twiggy Genie walkthrough

## Show the core flow first

Open the [live app](https://twiggy-genie-m7q6.onrender.com/) ahead of recording so it can wake up. Start with a fresh guest. Click Browse menus, choose a restaurant and add one dish. Point out the total, address and explicit confirmation. Confirm the simulated order. Show the empty bag and wait for the first automatic status change. For a second example, ask “Do you have dosa?” Show the options and the unchanged bag, then expand the trace to show which planner and ranker ran.

## Optional five-minute demonstration

1. Open a fresh guest session and show the profile. Choose Bengaluru, vegetarian, peanut exclusion and a ₹300 budget. Ask for something spicy in 30 minutes. Expand the trace. Explain how search, add and preview work.
2. Say “make it two”. Check the unchanged total. Decline, then ask for a fresh preview. Confirm once. Show the live status events and the empty bag.
3. In another fresh session, say “make it two” with no dish. Explain why a clarifying question avoids guessing.
4. In a guest session without a budget, order ten Mysore masala dosas and change the quantity to 45. The first yes above ₹2,000 should only prompt again. Say no to finish without placing this order.
5. Run the standalone MCP client and show the output schemas and cancellation. Open evaluation.json and discuss a failure.

## Questions worth rehearsing

**What if two clients submit the same preview?**  
The write transaction serializes both attempts. The first successful order consumes the stored quote. The second sees no valid quote. The race test asserts exactly one order row.

**When do you ask instead of acting?**  
A vague request, missing reference or unavailable dish needs clarification. Browsing returns choices. A concrete order can put a matching dish in the bag. Only an explicit approval of the current preview allows checkout. A high-value order requires another approval in chat.

**What did the evaluation change?**  
Missing inventory originally led to generic refusals. The revised flow runs a second search when possible and displays alternatives with the quantity, diet, exclusions and budget preserved. The user still chooses whether to substitute. The pass count stayed at 35. Tool calls rose from 2.7 to 3.125 per request. This is a usability improvement with a measurable cost.

**What is the AI doing?**  
Groq proposes search filters and local rules validate them. The local parser can also work independently. Try “Kuch chatpata dikhao 300 ke andar” in a fresh Bengaluru guest session. Expand the trace. Hybrid means BM25 and Indic-E5 both contributed to ranking. When just one dish family qualifies, BM25 is enough. Direct menu browsing and order approval skip Groq.

**Did I train a recommendation model?**

I used a pretrained Indic-E5-Small encoder. I combine its semantic matches with BM25 keyword matches and boost dishes and cuisines from past orders. On a separate check of 55 preference and city combinations, enabling the encoder improved top-three hits from 30 to 39. The supplied task score stayed at 35 out of 40. K-means is a possible future experiment.

**What failure can I reproduce?**

The catalogue guide said spice starts at 1. Comparing every open menu to the underlying rows revealed that this default hid 401 dishes, including 225 desserts. Allowing zero restored all 2,775 open listings. The regression test checks set equality and explicit spice filters. Separately, ratings once put desserts in a chatpata shortlist. Prioritizing reviewed taste matches fixed the live example.

**What does the sample suite miss?**  
The 40 rows repeat several templates across cities. A nonexistent restaurant in case 6 does not actually exercise an injected description. A large-order sample cannot be fulfilled locally in Pune. Separate integration tests cover the contaminated catalogue, large totals, quantity changes, stale previews and concurrent attempts.

## Submission draft

Twiggy Genie turns food requests into a reviewable cart and tracks simulated deliveries across six cities.  
FastAPI and authenticated MCP tools enforce dietary rules, budgets and expiring order confirmations for chat and external clients.  
Next I’d measure a live model on unseen multi-turn requests and improve substitutions where inventory is sparse.

## Release checklist

- Keep credentials and browser notifications out of recordings.
- Check deployed rate limits, trusted proxy settings and durable storage.
- [Public source repository](https://github.com/RSAgr/twiggy-genie)
- Recheck HTTPS, /api/eval/token, /mcp, sign-in, order events and a real external client before submission.
- Check the live link in a clean session and keep it available through 31 January. Submit the reviewed links and three-line description by 27 December at 11:59 PM IST. Complete the individual walkthrough.
