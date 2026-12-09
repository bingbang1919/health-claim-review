# Labeling guide (accuracy check)

You label 80 sentences from run 15 by hand. Jev then answers the same three
questions about the same sentences, and `misinfo eval-report` compares the two.
Your labels are the reference standard, so label what the sentence actually says,
not what you guess Jev will say. Jev hasn't seen these sentences yet.

## Steps

1. Open `eval/run15-v1.csv` in Numbers or Excel. Keep
   [claim-catalog-review.pdf](claim-catalog-review.pdf) open beside it for the claim codes.
2. For each row, read `sentence`, using `post` only as context, and fill in:

   | Column | What to write |
   |---|---|
   | `health_claim` | `y` or `n` |
   | `claim` | only if `y`: the code from the PDF (`V1`–`G3`), or `other` |
   | `stance` | only if `y`: `endorses`, `questions`, `rebuts`, `reports`, or `unclear` |
   | `notes` | optional: anything ambiguous, or a claim the catalog is missing |

3. Save it as CSV with the same name: in Numbers use File › Export To › CSV; in Excel
   use "CSV UTF-8". Don't change the `item` or `sentence` columns.
4. Run `misinfo eval-import run15-v1`. If any rows have problems, it lists them all
   and imports nothing; fix them and run it again. You can import a half-finished
   sheet: blank rows are skipped, and importing again updates earlier labels.

**Import before the catalog changes.** Claim codes come from the order of
`catalog/claims.json`, so if the medical review adds or removes claims, the codes
can shift. Once imported, labels are stored by claim and are safe.

## The three questions

These are the same definitions Jev gets.

**1. Is it a health claim?** Does the sentence state or imply a claim about health
that could be true or false: about disease, medicine, vaccines, treatments, cures,
nutrition, toxins, or how the body works? A health topic mentioned without a claim
is **not** one: a recipe, a product name on its own, a political opinion, a
headline label, or a list of hashtags.

**2. Which claim?** The catalog claim the sentence asserts, questions, reports,
**or argues against**.
- If it argues against a catalog claim, pick that claim. "Two doses of the MMR
  vaccine are 97% effective" argues against V7, so the claim is V7 and the stance is *rebuts*.
- If it's a real health claim that no catalog claim covers (for example "vitamin A
  supports eye health"), write `other`, and note in `notes` if it seems common.

**3. Stance:** the author's position on that claim.

| Stance | Meaning |
|---|---|
| `endorses` | The author asserts or promotes the claim as true. |
| `questions` | The author raises the claim as a question or insinuation without asserting it. |
| `rebuts` | The author argues the claim is false or misleading. |
| `reports` | The author relays what someone else says, without taking a side. |
| `unclear` | The author's position can't be determined. |

Read the post for context: a sentence that repeats a claim inside a post refuting
it *rebuts* the claim. For an `other` claim, the stance is toward the author's own
claim, which is usually *endorses*.

## Hard cases

- **Sarcasm and insults** ("vax cultist"): a claim only if a health claim is stated
  or clearly implied, not just an attitude.
- **Genuine questions** ("Is there formaldehyde in any vaccines?"): `n`. A
  rhetorical question that insinuates ("Why would they put primate viruses in
  vaccines?!") is `y` with stance *questions*.
- **News and public-health posts** ("Measles cases surpass 5,400"): a reported fact
  about health is a claim. The stance is *reports* if the author only relays it,
  *endorses* if they assert it themselves.
- **Ads:** "Kidney Cleanse & Detox Support, 60 capsules" is a product name: `n`.
  "Removes toxins your liver can't" is a claim: `y`, D1.
- **When unsure,** pick your best answer and write why in `notes`. Notes are kept
  and help explain disagreements later.
