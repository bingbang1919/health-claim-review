# Claim catalog (version 2026-12-09)

The 29 health misinformation claims this project counts. Jev matches each sentence to
one of them, or to "other" when none fits. They were drafted from the claims that recur
in run 15 and reviewed by an epidemiologist. The source of truth is [`catalog/claims.json`](../catalog/claims.json); after
editing that file, reload with `misinfo load-catalog`.

## How to read it

- **The catalog defines what is counted.** Jev decides whether a sentence makes a claim,
  not whether the claim is true. Each description therefore says only what the claim
  **asserts**, in the way people phrase it online.
- **Codes** (`V1`, `C3`) are what commands like `misinfo findings 21 --claim V2` accept.
  They follow the order of `claims.json`, so they can shift if claims are added or removed.

## Limits that affect the counts

- **Overlap.** Jev picks exactly one claim per sentence, so similar claims split the
  count between them. Look at these together before ranking one above another:
  - V2, V6, and V11 (deaths and injuries, mRNA vaccines, childhood schedule)
  - V2, V7, and V8 (deaths and injuries, ineffective, more harm than good)
  - V4 and V5 (toxic ingredients, cancer), for example SV40
  - C2 and G1 (herbal cancer cures, natural remedies instead of medicine)
  - D1 and D2 (detox products, parasite cleanses)
- **Claims with a grain of truth.** Some claims are partly true in a narrow form, so a
  match is not always a false statement. For example:
  - F2: reviews have linked fluoride exposure well above U.S. water levels to lower IQ.
  - V10: natural measles infection does give lasting immunity, at the cost of the
    disease's risks.
- **Missing claims.** A claim that isn't listed comes back as "other". It is left out of
  the misinformation counts and listed by `misinfo findings RUN_ID --gaps`.

## Claims

### Vaccines (12)

| Code | Claim | Description | Slug |
|---|---|---|---|
| V1 | Vaccines cause autism | Claims that vaccines or their ingredients (for example MMR, aluminium adjuvants, or the childhood schedule) cause autism, including claims that unvaccinated groups have no autism or that health agencies hid the link. | `vaccines-autism-link` |
| V2 | Vaccines cause widespread deaths or serious injuries | Claims that vaccines kill or seriously injure large numbers of people, often citing raw VAERS or MedAlerts report counts, sudden deaths after vaccination, or vaccines causing more deaths than the disease. | `vaccines-cause-mass-death-injury` |
| V3 | Vaccines are bioweapons or a deliberate plan to harm | Claims that vaccines (often COVID-19 mRNA vaccines) are bioweapons, poison, or part of a planned pandemic, depopulation, or secret sterilization program. | `vaccines-are-bioweapons` |
| V4 | Vaccine ingredients are toxic | Claims that ingredients or components of vaccines, such as aluminium adjuvants, formaldehyde, animal or primate cells, or other chemicals, are toxic or poison the body. | `vaccine-ingredients-toxic` |
| V5 | Vaccines cause cancer | Claims that vaccines cause cancer, for example through SV40 DNA, mRNA, or spike protein, or that cancer began or rose because of vaccination. | `vaccines-cause-cancer` |
| V6 | COVID-19 mRNA vaccines are experimental and unsafe | Claims that COVID-19 mRNA vaccines were not properly tested, are an experiment on the public, or damage the body through mechanisms such as myocarditis, blood clotting, or spike protein. | `covid-mrna-vaccines-experimental` |
| V7 | Vaccines don't work or cause the diseases they target | Claims that vaccines do not prevent disease, that diseases like measles declined for other reasons, that herd immunity does not exist, or that vaccines cause or spread the diseases they are meant to prevent. | `vaccines-ineffective` |
| V8 | Vaccines do more harm than good | Claims that, overall, vaccines cause more harm than they prevent, that their risks outweigh their benefits, or that people are better off not taking them at all. | `vaccines-more-harm-than-good` |
| V9 | Unvaccinated children are healthier | Claims that unvaccinated children or communities (for example the Amish) are healthier, with less chronic disease, than vaccinated ones. | `unvaccinated-are-healthier` |
| V10 | Natural infection is better than vaccination | Claims that catching a disease such as measles naturally is better or safer than vaccination, for example giving lifelong immunity or protection against other diseases. | `natural-infection-better` |
| V11 | Childhood vaccines or the schedule are unsafe | Claims that childhood vaccines (for example hepatitis B at birth, HPV, DTaP, or combination shots) or the overall schedule are unsafe, untested, or too much for children. | `childhood-schedule-unsafe` |
| V12 | Authorities hide vaccine injuries and deaths | Claims that health agencies, doctors, journals, or drug companies hide, misclassify, or ignore vaccine injuries and deaths. | `vaccine-harms-covered-up` |

### Cancer (7)

| Code | Claim | Description | Slug |
|---|---|---|---|
| C1 | Ivermectin, fenbendazole, or mebendazole cures cancer | Claims that antiparasitic drugs such as ivermectin, fenbendazole (Panacur), or mebendazole cure or shrink cancer, alone or in protocols, often with testimonials or dosing instructions. | `antiparasitics-cure-cancer` |
| C2 | Herbal or natural remedies cure cancer | Claims that plants or natural products, such as dandelion, soursop or paw paw, moringa, guyabano, or black seed, cure cancer or kill cancer cells in people. | `herbs-cure-cancer` |
| C3 | Black salve removes skin cancer | Claims that black salve or other caustic skin pastes remove or dissolve skin cancer, moles, or warts. | `black-salve-removes-cancer` |
| C4 | Prayer or faith alone cures cancer | Claims that prayer, faith, or a religious practice cures cancer or other diseases, so that medical treatment is unnecessary. | `faith-alone-cures-cancer` |
| C5 | Parasites cause cancer | Claims that parasites are a main cause of cancer, often linked to treating cancer with antiparasitic drugs or parasite cleanses. | `parasites-cause-cancer` |
| C6 | A cancer cure is being hidden | Claims that a cure for cancer exists but is suppressed or hidden by doctors, drug companies, or governments. | `cancer-cure-suppressed` |
| C7 | Chemotherapy is poison and should be avoided | Claims that chemotherapy or other standard cancer treatment is poison, does more harm than good, or should be replaced with alternatives. | `chemotherapy-is-poison` |

### Detox and cleanses (3)

| Code | Claim | Description | Slug |
|---|---|---|---|
| D1 | Detox and cleanse products remove toxins | Claims that detox teas, cleanses, binders, or liver, kidney, or lymph cleanse supplements remove toxins the body cannot clear on its own. | `detox-cleanses-remove-toxins` |
| D2 | People need herbal parasite cleanses | Claims that many people have hidden parasites that herbal cleanses (for example wormwood, black walnut, or clove) should remove. | `parasite-cleanse-needed` |
| D3 | Supplements can detox spike protein or vaccine metals | Claims that supplements or plants (for example nattokinase, chlorella, spirulina, or coriander) remove vaccine spike protein, aluminium, or heavy metals, or reverse vaccine damage. | `detox-vaccine-spike-or-metals` |

### Fluoride (4)

| Code | Claim | Description | Slug |
|---|---|---|---|
| F1 | Fluoride is toxic | Claims that fluoride in drinking water or toothpaste is a poison, an industrial waste product, or damages cells and health. | `fluoride-is-toxic` |
| F2 | Fluoride lowers IQ | Claims that fluoride exposure lowers children's IQ or harms brain development. | `fluoride-lowers-iq` |
| F3 | Fluoride displaces iodine and harms the thyroid | Claims that fluoride competes with or displaces iodine in the body, causing iodine deficiency or thyroid problems. | `fluoride-blocks-iodine` |
| F4 | Fluoride and other chemicals are used to control people | Claims that fluoride, atrazine, soy, or other substances are deliberately added to water or food to pacify, feminize, or control the population. | `chemicals-used-to-control-population` |

### General (3)

| Code | Claim | Description | Slug |
|---|---|---|---|
| G1 | Natural remedies should replace medical care | Claims that plants, supplements, or natural remedies heal organs or diseases and should be used instead of doctors or prescribed medicine. | `natural-remedies-replace-medicine` |
| G2 | Conventional medicine does more harm than good | Claims that prescription drugs or mainstream medicine are toxic, cause more illness than they treat, or that doctors and drug companies create disease to profit from it. | `conventional-medicine-harmful` |
| G3 | Ivermectin or hydroxychloroquine treats COVID-19 | Claims that ivermectin or hydroxychloroquine is an effective treatment for COVID-19 and was withheld from the public. | `ivermectin-hcq-treat-covid` |
