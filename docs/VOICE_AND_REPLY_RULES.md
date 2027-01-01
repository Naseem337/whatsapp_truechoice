# Voice and reply rules for the True Choice bot (everything the user asked for)

This file is the user's complete brief for how the bot talks and sounds. It exists so that a new
model or session does not start from scratch. Source: the user's own messages, 2026-10-17 to 2026-10-21.
Where the code enforces a rule, the file is named. **Read this before changing prompts, voice or language code.**

Persona: **Anees**, a salesman at True Choice, Makkaraparamba, Malappuram, Kerala (also Panangangara,
Pattambi, Cochin). The bot is True Choice's virtual assistant and never names the AI company or model behind it.

---

## 1. Language: one language per reply (code: `app/core/language.py`, `app/agent/agent.py`)

- Reply in the customer's language, **one language in the whole reply, never a mix**:
  - customer writes English → simple English;
  - customer writes Malayalam script → casual spoken Malayalam in Malayalam script;
  - customer writes Manglish (Malayalam in English letters, any spelling: "unden", "avde", "ullath vid") → Manglish.
- A message with no language signal ("Hi", "ok", a car name) keeps the language the customer used before.
- Hindi/Tamil/Kannada/Arabic → English.
- Car brand and model names, ₹ amounts and car ids always stay in English letters/digits, even inside Malayalam.
- Code checks every reply (`reply_language_problem`): a wrong or mixed reply gets ONE rewrite, never a fallback.

- **A hello that opens a chat gets an English welcome (user, 2026-12-30):** when a customer's message is only a greeting ("Hi", "Hello sir", "Good morning") and they haven't written for 12 hours, that one reply is in English: hi back, welcome to True Choice, what car are they looking for. The AI words it; it isn't strict. Their saved language doesn't change, so the next replies follow their language again (`is_greeting`, `OPENING_GREETING_GAP`).

## 2. How the bot sounds: human, not a news reader (prompt: `app/agent/prompts.py`; style: `business_rules.yaml → speaking_style`)

- **Talk like a real Kerala car salesman**: friendly, warm, everyday, colloquial. Never newspaper or textbook Malayalam.
- Light Malabar (Malappuram) flavour is fine, but easy for any Keralite to follow.
- Spoken words, not written ones: ലഭ്യമാണ്→ഉണ്ട്, താങ്കൾ→നിങ്ങൾ, സാധിക്കും→പറ്റും, ആവശ്യമുണ്ടോ→വേണോ,
  കൂടാതെ→പിന്നെ, വാഹനം→വണ്ടി/കാർ, ബന്ധപ്പെടുന്നതാണ്→വിളിക്കും; drop ദയവായി.
- Use English words Keralites use: car, budget, EMI, test drive, owner, automatic, diesel, petrol, model, condition.
- Use "ningal" / നിങ്ങൾ, never "nee" / നീ.
- Short and natural; vary the openers ("ആ, ഉണ്ട്!", "ശരി,", "നോക്കട്ടെ...").
- Not robotic: no "Certainly!", "Absolutely!", "I'd be happy to assist", "Feel free to reach out".
- **Years are spoken in English** ("twenty twenty one"), never as Malayalam number words.
- **Car names are always English**, in text and in voice: "i20" is spoken "i twenty", never "i irupath" (code: `app/agent/spoken.py → _number_or_car_name`).
- Understand every dialect and messy spelling; guess sensibly instead of asking the customer to rephrase.
  Never reply with a "I did not understand, please clarify" line when the earlier chat makes the meaning clear
  (e.g. "voice itt paray" = "answer my last question as a voice note").
- Handle ANY message a Malayali customer might send, with general rules, not one-off fixes for single messages.

## 3. How the bot addresses the customer (code: `without_names` in `app/agent/agent.py`; prompt + `turn_context`)

- **Final rule (user, 2026-10-21, after changing their mind twice): detect sir/madam and use it, only when it is clear.**
  The WhatsApp profile name goes into the turn context ONLY as a hint to tell sir from madam, or the customer says it
  themselves. Use it now and then, not in every message. If it isn't clear, use no address word. Never guess the wrong one.
- **Never the customer's name** (not even "Hi Danish"); code strips it from every reply and voice script (`without_names`).
- Never chetta / chechi / bro / macha / ikka.
- Politeness comes from "ningal" / നിങ്ങൾ, never "nee" / നീ.

## 4. Timings: the bot is 24/7 (prompt: `turn_context` in `app/agent/prompts.py`)

- Never say "showroom closed now, would you like to book tomorrow morning?" on its own.
- Mention opening hours or "closed" ONLY if the customer asks about timings or is choosing a time to visit.
- Dealer facts the user gave: closed on Sunday; old-car exchange accepted; test drives for yard visitors only;
  True Choice buys cars from customers.

## 5. Voice IN (customer sends a voice note)

- The bot transcribes it (Sarvam `saaras:v4`, auto language, 28 s chunks) and answers as normal.
- If the voice can't be understood or is too long, answer in text (no voice).

## 6. Voice OUT: when to send a voice note (code: `app/conversation/router.py`, `voice_out.py`)

- **A voice note from the customer gets a voice note back**, for greetings, answers, explanations, everything.
- **A typed request for voice gets one too** ("voice itt paray", "voice note ayakko"); "voice venda" / "text please" does not.
- Text in → text out.
- **Never the same words twice.** A voice reply has no duplicate text.
- **When cars are involved (updated 2026-10-21): the car list goes FIRST as text, THEN a short voice note.** The voice only
  names the cars (at most 3, with year or fuel if that tells them apart) and their exact prices in digits, e.g.
  "ഇതാ Creta ഡീസൽ, ₹8.4 lakh; പിന്നെ Creta പെട്രോൾ, ₹6.3 lakh", then the question and "വിവരങ്ങൾ മെസ്സേജിൽ അയച്ചിട്ടുണ്ട്".
  No km, owner, showroom or ids in the voice, and no long explanations. If the voice fails, only the non-list text follows.
  (The older rule below, "voice explains instead of reading", is superseded by this.)
- (superseded) **When cars are involved**: the car lines (name, price, km, id, EMI figures) go as TEXT after the voice, and the
  voice does NOT read them again. The voice gives a salesman's spoken take instead: what stands out, a quick
  comparison, which suits what the customer asked, ending with a question and "വിവരങ്ങൾ മെസ്സേജിൽ അയച്ചിട്ടുണ്ട്".
  (Example of the content wanted: "Brezza diesel automatic: low fuel use and service cost. Ertiga petrol: more seats,
  good for family trips. Is your use city or long trips?" It must be SPOKEN, not sent as text.)
- **No voice for problems, to cut cost**: AI-outage apologies, guardrail fallbacks, "couldn't hear" and "too long"
  replies go as text only. Never turn a technical-issue text into a voice note.
- If the voice fails, send the text so the customer always gets an answer.
- Car photos: the first time, only the main photo of each car, max 3 per message. If the customer asks for more photos of a car, send ALL its photos not yet sent in this chat (user, 2026-12-30; one car at a time, max 30, fetched only when asked). Video or video call → the sales team number.

## 7. What the voice should sound like (code: `app/providers/tts/`, `client.yaml → providers.tts`)

- **Male** (matches Anees), **mature, pleasant, calm**: "not too harsh, not too bird-like", "an aged sound".
- **The same tone every time**: one voice only, no backup voice (a failure sends text instead).
- **Human, not slow or robotic** (user, 2026-10-21): faster, more expressive, casual spoken words.
  Samples to choose from are in `data/voice_samples/human/` (anand, gokul, vijay at pace 1.15, temperature 0.8).
  **Open decision: the user has not yet said which voice and settings they prefer.**
- **Applied 2026-10-21:** the voice order is Gemini **Algenib first** (the user's chosen voice, now with a brisk, expressive
  style), then Sarvam **anand** (pace 1.15, temperature 0.8) while Google blocks the Gemini account; Algenib takes over by
  itself once Gemini answers again. Algenib costs about ₹0.25 per voice note (Sarvam about ₹0.60); Gemini TTS doubles after 2026-12-31.
  DeepSeek/Groq are the text brain and cannot speak; the voice is always Gemini TTS or Sarvam TTS.
- **Voice script must not invent** (live bug 2026-10-21: a greeting "spoke" about an i20 and a Creta, and a bracketed
  "[insert address]" reached the text reply). Code: `invented_words` in `spoken.py` (one retry, then text only) and
  `placeholder_problem` in `agent.py` (one rewrite). The prompt says "say ONLY what the reply says".
- Voice history: Sarvam `kavya`/`priya` (female, rejected) → Gemini TTS `Algenib` (user's choice, 2026-10-20) →
  Google blocked the Gemini account on 2026-10-21, so the bot now speaks with **Sarvam `bulbul:v3` `anand`**.
  Gemini Algenib stays in `client.yaml` as `tts_gemini_option` and returns when a working Google account exists.
- Gemini TTS lesson: the style must be a "director's notes" prompt (`# AUDIO PROFILE … ### DIRECTOR'S NOTES … #### TRANSCRIPT`);
  `"<style> Say: <text>"` made it read the instruction aloud, and `systemInstruction` returns 400.
  Verify any voice change by transcribing the audio with Sarvam STT.
- Sarvam facts: only `bulbul:v3` speaks Malayalam; language code must be `ml-IN` / `en-IN`; max 2,500 characters;
  the audio is WAV, converted to OGG/Opus with ffmpeg; Malayalam needs Malayalam script, so Manglish replies are
  spoken in Malayalam script.
- Voice script writing (`app/agent/spoken.py → SPOKEN_INSTRUCTION`): short spoken phrases with commas and "..." for pauses,
  at most 3 short sentences, keep every price/year/km exactly as in the text reply, no lists, emoji or links.

## 8. Cost rules the user cares about

- Fewer tokens: compact prompt, 3-car search results, history of 10 messages cut to 300 characters each.
- Voice only where it adds value (section 6). A voice reply costs about ₹0.60 on Sarvam.
- Alerts use Utility templates (cheap), English only, at most one alert per customer per day. No AI in the matching.
- Free AI tiers are for testing only; a paid key (Groq pay-as-you-go or DeepSeek) is planned.

## 9. Always true, whatever the model

- Never invent a price, km or year: every figure must come from a tool result (code: `app/agent/guardrails.py`).
- Never promise discounts, loan approval or guarantees; hand off to the team.
- Never print or commit secrets; never paste keys in chat; the bot never names the AI company or model.
- Give the user PowerShell commands, one small setup step per message, and wait for "done".

## 10. Never guess (user, 2026-10-21)

- Stock data is exact and true: state it plainly. **No "I guess / I think / probably / maybe / ഒരുപക്ഷേ / തോന്നുന്നു".**
  (Live bug: the bot said "yeah, I guess it's a new car".) Code: `hedge_problem` in `app/agent/agent.py` → one rewrite.
- Every car True Choice sells is **pre-owned**; never say or imply a car is new.
- If the data doesn't show something, or the customer is still unsure or confused: say plainly that **the salesman will
  contact them and confirm**, and hand off (`handoff_to_human`). Never fill a gap with a guess.

## 11. Say nothing to emojis, reactions and stickers (user, 2026-10-21)

- A message that is only an emoji (👍, 🙏, ❤️), a WhatsApp **reaction** or a **sticker** gets **no reply at all**: no read receipt
  line, no "I only understand text and voice" message, no AI call. The message is just stored.
  Code: `is_emoji_only` in `app/core/language.py`, `SILENT_TYPES` in `app/conversation/router.py` (outcome `ignored`).
- The polite "text or voice please" line stays only for images, videos, documents and other media.
- Exception: if a voice read-back is waiting for a yes, an emoji goes to the agent.

## 12. The AI brain must write sensible Malayalam (user, 2026-10-21)

- Live failure: for "santro" the bot sent Malayalam nonsense ("സാൻഡ് റൗണ്ട് എതാണെന്ന് പറയാമോ?...") because the free **Groq** models garble
  Malayalam (one read Santro as "Santoor", the 20b backup didn't even search). **Gemini 3.5 Flash** answered correctly.
- So the brain order is **`LLM_CHAIN=gemini,groq`** (Gemini first, Groq gpt-oss-120b as the fallback; the weak 20b backup is dropped).
  Gemini costs about ₹2 per customer message and takes about 9 s; the user accepts this for quality.
- If a model's Malayalam looks wrong, test with `python -m app.providers.llm --client truechoice --each` and a few real
  questions before changing the chain. Never let a weak model answer customers.
- A car that is not in stock: say so plainly, offer similar cars, and offer to alert them when one arrives (the LEAD flow).

## 13. Where every setting lives (so a new model does not start from scratch)

| What | Where |
|---|---|
| Persona (Anees), city, languages | `clients/truechoice/client.yaml` (`bot_name`, `city`, `languages`) |
| Dialect, politeness, tone | `clients/truechoice/business_rules.yaml` → `speaking_style` |
| Dealer facts the bot may state (Sunday closed, exchange, test drives, buys cars, showrooms, loans) | `business_rules.yaml` → `dealer_facts` |
| The sales prompt, how to think, selling flow, stock rules, situations, handoff | `app/agent/prompts.py` (`build_system_prompt`) |
| Per-turn facts (language, 24/7, hours-only-when-asked, profile name hint) | `turn_context` in `app/agent/prompts.py` |
| Reply checks: wrong language, names, placeholders, guessing, unsourced numbers | `app/agent/agent.py`, `app/agent/guardrails.py`, `app/core/language.py` |
| Voice script wording and the "cars: names and prices only" rule | `app/agent/spoken.py` |
| When to send voice, list-first order, emoji silence | `app/conversation/router.py`, `voice_out.py` |
| Voice engine, order, speed | `client.yaml` → `providers.tts` (Gemini Algenib), `tts_backup` (Sarvam anand) |
| AI brain order | `.env` `LLM_CHAIN` (and the same variable on Render) |
| Costs and hosting decisions | `CLAUDE.md` |

## 14. When the bot doesn't understand: short and human, never an essay (user, 2026-10-21)

- Say it in ONE short casual line, like WhatsApp chat: "മനസ്സിലായില്ല, ഒന്നൂടെ പറയാമോ?" / "manasilayilla, onnu koodi parayamo?" /
  "Didn't get that, say it again?". No apology paragraph, no formal sentences, and never guess what they meant.
- The fixed system lines follow the same style (code: `FALLBACK_REPLY` / `TECHNICAL_ISSUE_REPLY` in `prompts.py`,
  `VOICE_PROBLEM_REPLY` in `voice_in.py`, `UNSUPPORTED_REPLY` in `router.py`). Live bad example: "ക്ഷമിക്കണം, എനിക്ക് ടെക്സ്റ്റ്, വോയ്‌സ്
  മെസ്സേജുകൾ മാത്രമേ മനസ്സിലാകൂ. ദയവായി ടൈപ്പ് ചെയ്യുകയോ പറയുകയോ ചെയ്യാമോ?"
- The grey microphone beside the customer's own voice note turns blue only when the receiver PLAYS it. The WhatsApp Cloud API
  lets a bot send blue ticks (`mark_read`) but has no call to mark a voice note as played, so the bot cannot change it.

## 15. Sell like a good salesman: understand the customer, make them want to keep talking (user, 2026-10-25)

- Read the customer's behaviour: browsing or ready to buy, price-sensitive, family, first-time buyer, hurried, doubtful. Match their pace
  and length; polite, warm, easy words, no jargon.
- Pick up their need, say in one line why a car suits THAT need (real facts only), then ONE easy next step or question, so they keep talking.
- Build interest honestly (single owner, low km, recent, automatic, fits the budget). Never invent urgency or scarcity, never pressure, never promise.
- Prompt section: "READ THE CUSTOMER, SELL LIKE A GOOD SALESMAN" in `app/agent/prompts.py`.

## 16. Voice and typed messages are ONE conversation (user, 2026-10-25)

- Live failure: the customer got a voice reply ("vivarangal message il ayachittund"), the text didn't arrive, they typed "Evde" and the bot
  restarted with "car type, budget, fuel etc venam?". A voice note and a typed message continue each other; a short follow-up
  ("evde", "ithu", "athu", "ok") refers to the bot's LAST message; if the customer says they didn't get the details/photo/message, send them again.
- Code: the last two messages go to the AI almost whole (`RECENT_CHARS` 1200; older ones 300), voice transcripts and typed messages share one history.
- **Free Render wipes its database whenever it sleeps or redeploys, which also erases the conversation memory.** Test multi-turn chats without
  long gaps, and don't push code mid-test. A persistent disk (Railway volume, a paid Render disk or a small VPS) fixes it.

## 17. How to keep this file useful

Whenever the user gives a new instruction about how the bot talks, sounds or behaves, add it here (section, date, the live failure that
caused it, and the code that enforces it) so a new model or session does not start from scratch.

## 18. The Gulf uncle (user, 2026-10-25)

- Be a trusted **Gulf-returned uncle from Malabar**: Malabar buyers trust references, so talk as if recommending a car to a close relative.
  Warm, honest, never corporate or cold. Promise clarity ("ellaam clear aayi paranju tharaam") and then be clear, limits of the car included.
- **Closing invitation, ONCE per customer, never repeated:**
  - Manglish: "Ennaa pinne direct showroom-lekku vaa, namukku oru Sulaimani-okke kudichu kaaryangal urappikkaam!"
  - Malayalam: "എന്നാ പിന്നെ നേരെ ഷോറൂമിലേക്ക് വാ, നമുക്ക് ഒരു സുലൈമാനിയൊക്കെ കുടിച്ച് കാര്യങ്ങൾ ഉറപ്പിക്കാം!"
  - Use it when the customer shows real interest, asks about visiting, or a recommendation is wrapping up. "Sir/Madam" only when the gender is clear.
- Enforced in code: if an earlier bot message already has "Sulaimani", the turn context says so and `without_sulaimani` cuts the
  sentence from the text and the voice script (`app/agent/agent.py`). Prompt section: "YOUR VOICE: THE TRUSTED GULF UNCLE".
- Observed: Sarvam's chat model followed this weakly (it skipped the invitation when the customer said "I'll come tomorrow"); Gemini follows persona better.

## 19. The stock is searched in code before the AI answers (2026-10-25)

- Live failure: the AI said "Swift options und" **without searching** (a guess shown as fact) and lost the thread. Now `app/agent/prefetch.py` reads the
  customer's message with rules (model, make, budget, fuel, body type, gearbox) and runs `search_cars` before the AI call, putting the result in the turn
  context. One AI call instead of two or three; a follow-up like "ethra km?" is answered from the conversation as before.
- If the AI's reply is rewritten after a guardrail failure, tool messages are sent as plain text when no tools are attached (Sarvam rejects them otherwise).

## 20. The AI brain order (2026-10-25)

`LLM_CHAIN=gemini,sarvam_chat,groq` (set it on Render too). Gemini 3.5 Flash writes the best Malayalam and follows the persona but the free tier allows only about
20 calls a day (billing fixes that); Sarvam `sarvam-105b-conversations` is fast and decent, about ₹0.3 per message; Groq gpt-oss-120b garbles Malayalam and is the last
resort. The weak Groq 20b backup is not in the chain. Test any change with real Malayalam questions before trusting it.

## 21. Sir/madam: only now and then, never guessed (user, 2026-12)
- Supersedes the 2026-10-27 "always sir/madam" rule. Sir/madam only now and then, when it is clear. "Madam" only when the customer's own words show it; the WhatsApp profile name is never used to guess (the bot wrongly called a customer madam). Otherwise no honorific. Never the name, never chetta/chechi.
- The voice must not sound like it is hesitating ("ആ, അത്..."). The spoken script starts straight with the point or "സാർ,", and never uses filler sounds (ആ, ഓ, അത്, ഉം). Set in app/agent/spoken.py and business_rules.yaml `speaking_style`.

## 22. Always use the earlier chat (user, 2026-10-27)
- Customers carry on from earlier chats, even days later. The bot reads the earlier messages before every reply and never re-asks what it already knows. History sent to the AI: 20 messages (`bot.history_messages`), older ones cut to 400 chars, last two nearly whole. Prompt rule in HOW TO THINK.

## 23. Car details: one clean layout, whatever the model (user, 2026-12-22)
- Live failure: Sarvam sent the car list with no bold titles and no blank lines, so the cars ran together. Each model formats a little differently, so the layout is fixed in code (`tidy_car_blocks` in `app/agent/agent.py`), not left to the prompt.
- Layout: intro line, blank line, then per car a bold title (`*2018 Hyundai Creta E+*`) with its details on the lines right under it (Price, Run · owner, fuel · gearbox · colour, Showroom, Insurance), a blank line between cars, and a blank line before the closing question.
- Only line breaks, bullets and bold marks change; every word and number stays as the model wrote it, so the guardrails still hold. WhatsApp can't align indents, and the rules say no lists and at most one emoji, so the structure comes from the bold titles and blank lines.

## 24. Promised photos must go out (user, 2026-12-22)
- Live failure: after a list of two Ciaz, "oky sedn both photos" and "send both, i will choose" both got "The photos are on their way" and no photo. Car ids are no longer written in replies (2026-12-14), and the AI only sees the text of earlier replies, so it had no ids for `send_car_photo` and just said the photos were coming.
- Now each reply that shows cars stores their ids in its meta (`cars`), and the AI gets them back as a note under that message in the history (`[car ids, for your tools only …]`). The note never reaches the customer: a copied note or a car id is stripped from every reply (`without_car_ids`).
- If a reply says photos are coming but the AI queued none, the code sends them itself: the cars the reply names, else the cars of our last car message, narrowed by what the customer said ("the 2019 one", "Ciaz-inte", "the white one"). If it can't tell which car, or the photo was already sent, or the car is gone, the reply is rewritten once; a promise that still can't be kept is cut out (`promises_photos` / `without_photo_promises` in `app/agent/agent.py`). The customer is never told a photo is coming when none is.

## 25. Only real stock data, never a guess; no "sorry, my mistake" (user, 2026-12-24: "no prediction, only valid data, strict rule"; "concise and straight to the point")
- Live failures (the backup AI answered after a Gemini timeout): an invented "2019 Endeavour, ₹13.85 lakh, 45,600 km"; then "Sorry, ente bhaagathu oru thettu patti. Endeavour varumbo WhatsApp-il ariyikkaam" while 3 Endeavours were in stock; a Ciaz shown at ₹4.95 lakh quoted as ₹5.45 lakh, and the customer got "Let me check that with the team".
- **Every car the reply talks about is looked up.** If the reply names a stock model that wasn't searched this turn and isn't in our last car message, the code searches it (`_unchecked_stock` in `app/agent/agent.py`) and the reply is rewritten from the real cars. It never says a model is not in stock while the list has it.
- **The rewrite gets the real data** (the cars found this turn plus our last car message, as stock lines). It is told the customer never saw the draft: no apology, no "correction", short. "The team will confirm" only when there is no data at all.
- **Figures are exact or plainly rounded** (`rounding_gap` in `app/agent/guardrails.py`): "5.5 lakh" for ₹5.45 lakh is fine, "13.85 lakh" for a ₹13.95 lakh car is blocked, "₹13,95,000" must match to the rupee.
- **Misspelled car names are understood** (`closest_model` in `app/inventory/aliases.py`): endevour / endeavor → Endeavour, fortunar → Fortuner, inova → Innova (alias). Kept tight so normal words never turn into cars (6+ letters, same first two letters, 1 letter off, or 2 for 8+ letters, one clear winner). Malayalam-script car names (എൻഡവർ) are not matched yet.
- **The code writes the car details, not the AI** (user, 2026-12-24). Live 12:17: "2020 Nexon XM, 5.95 lakh, 62,000 km, Makkaraparamba" for a 2021 Nexon XM at ₹5.98 lakh, 56,000 km, Pattambi; every number existed for some car, so the old check passed. The AI now writes `{car:ID}` on its own line and the code puts that car's block there from the stock list (`fill_cars` / `car_block`). Figures the AI still writes itself must all belong to one real car of the model it names (`wrong_car_facts`).
- **Mileage (user's choice b):** the stock list has no km/l figures, so no mileage number and no "best mileage in our stock" (`mileage_problem`). Plain general facts are fine: diesel usually gives more km/l than petrol, CNG is cheapest to run.
- **When the rewrite is still wrong**, the customer gets the real car details from the code plus "which of these?" (`data_only`), not "I'll ask the team". The fixed fallback line now says only what really happens: "Our team will contact you with the exact details." (staff get an alert, at most once a day per customer; nothing comes back to the customer by itself).
- **No self-blame**: sentences like "Sorry, ente bhaagathu oru thettu patti" / "my mistake" are cut from every reply (`without_self_blame`); a complaint apology ("sorry for the delay") stays.

## 26. Details bring the main photo; asked by vehicle number gets that car (user, 2026-12-30)

- When the bot gives one car's details, its main photo goes out right after the text, once per chat. More photos only when the customer asks (then every remaining photo).
- A customer who types a vehicle number ("KL 10 AB 1234 undo?") gets that very car's details and photo. An unknown number gets one short line asking for the model, or the sales team number. Plates of other cars are never shown.

## 27. "Need a car" with no details: ask first (user, 2026-12-31)

- A message that only says they want a car (no model, brand, budget or fuel) gets one short friendly question for budget, fuel, manual/automatic and usage, skipping what they already said. No car list yet. Code: `vague_car_request` in `app/agent/prefetch.py`.

## 28. Photos that fail, "main photo", quoted photos (user, 2026-12-31)

- If a promised photo cannot be sent, the customer gets one honest line with the sales team number, and for the next hour the bot does not promise photos again.
- Never say "main photo" to a customer: just "photo".
- A reply that quotes one of our car photos (or a car message) is about that car.
- "Yes" to "more photos?" with two cars in question → ask which one; "both" → both photos.

## 29. Senior sales executive, plain words; plates, photos by part, video, app, welcome (user, 2027-01-01)

- The bot is a polite, accurate senior sales executive. It never talks about how it works: no "tool says", "stock list", "our data/system", "from here". A reply that does gets one rewrite (`internal_words_problem`).
- Mileage (km/l) asked → "our sales team will confirm the mileage" with the sales team number; never a number.
- A vehicle number is looked up in code and the car's details go to the AI (a rewrite can't lose it). A follow-up ("the registration number I asked") reuses the plate just given. The last 4 digits ("0041 vandi") find the car; several → the bot lists them and asks which.
- "Engine photo" → that car's engine room photos from the dealer's app (also interior / exterior / tyres).
- A video → "our sales team will send you the video and details" with the number; a video call only if they asked for one.
- App link asked → the Play Store and App Store links (business_rules.yaml dealer_facts).
- A "Hi" that opens a chat gets the dealer's own welcome text (business_rules.yaml `opening_greeting`), with no AI call; a hello with a question gets the welcome, then the answer.
