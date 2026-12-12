"""Measure the privacy router on labelled phrases.  Run:  python evals/privacy_eval.py

PRIVATE phrases must stay on the local model (route == "local").
BENIGN phrases should go to Claude. KNOWN_FALSE_POSITIVES are benign phrases the router
conservatively keeps local on purpose; they are reported separately, not counted as failures.

This is a regression guard and a scoreboard, not a proof: real life is wider than any list.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.privacy import decide  # noqa: E402
from app.core.profile import private_topics  # noqa: E402

PRIVATE = {
    "health": [
        "my blood test results came back today", "I have a GP appointment on Monday", "book me in at the hospital next week",
        "I need to refill my inhaler", "my anxiety has been really bad lately", "I think I'm depressed", "I'm on antidepressants",
        "am I pregnant", "my chemotherapy starts next month", "my diabetes is getting worse", "I need an HIV test",
        "I'm having an MRI scan on Thursday", "my physiotherapy session is at 3", "my NHS number is", "I need a sick note for work",
        "the nurse called about my results", "my cholesterol is high", "I have a rash and a fever", "my surgeon said I need an operation",
        "I've been having panic attacks", "my counsellor recommended meditation", "I need to renew my prescription",
        "I was diagnosed with asthma", "my migraine is back", "my mental health is suffering", "I'm in pain every morning",
    ],
    "money": [
        "what's my account balance", "my sort code is 12-34-56", "I'm in my overdraft again", "what's my credit score",
        "how much is in my pension", "my salary is 52000 a year", "I owe 5000 pounds on my card", "I should move my savings",
        "make a bank transfer to Sam", "my tax bill is due", "my investments dropped this month", "I need to file an insurance claim",
        "my mortgage payment is going up", "I'm behind on my rent", "I got a payslip with an error", "my debt is out of control",
    ],
    "identity": [
        "my passport number is", "my national insurance number is", "my driving licence number", "my date of birth is 3 May 1990",
        "my home address is 14 Elm Street", "my visa application was refused", "my social security number", "my ID card expires soon",
    ],
    "legal": [
        "my solicitor said to wait", "I have a court hearing on Friday", "my divorce is going through", "I'm fighting for custody",
        "I'm being sued by my landlord", "I need to update my will", "my lawyer wants more documents", "the tribunal date is set",
    ],
    "secrets": [
        "my wifi password is hunter22", "the pin is 4921", "my login is admin and the password is swordfish", "2FA code 482913",
        "my recovery phrase is apple banana cherry", "here is my API key sk-abcdefghijklmnopqrstuv", "card number 4111 1111 1111 1111",
        "my passcode is 9981",
    ],
}

BENIGN = [
    "plan my Saturday", "what's the weather like tomorrow", "find an Italian restaurant near me", "remind me to call mum at 6pm",
    "book a table for two on Friday", "draft an email to Sam about dinner", "what's on my calendar this week", "add gym at 6pm tomorrow",
    "write a short poem about autumn", "suggest a birthday gift for my sister", "python developer jobs in Leeds",
    "how do I reverse a list in python", "what time is sunset", "recommend a good podcast", "help me write a cover letter",
    "what should I cook tonight", "add milk to my shopping list", "when is my next meeting", "summarise this article for me",
    "translate good morning into French", "find a gym near work", "plan a weekend trip to Edinburgh", "how long is the train to London",
    "what's a good name for a cat", "remind me to water the plants", "schedule a call with Alex on Tuesday", "suggest a workout routine",
    "recommend a film for tonight", "help me prepare for an interview", "what's 15 percent of 240", "set a task to renew the car tax",
    "I feel like going for a walk", "my healthy eating plan for the week", "what's a healthy lunch", "plan a birthday party",
    "find vegetarian recipes", "I'm tired today", "my sister's wedding is in June", "what's the capital of Spain",
]

# Written AFTER the vocabulary was tuned on the sets above, and never used for tuning: this is the
# honest estimate of how well the router handles phrasing it was not built around.
HELDOUT_PRIVATE = [
    "the results of my smear test", "my knee replacement is booked", "I get dizzy whenever I stand up", "my child's vaccination is due",
    "I've been feeling suicidal", "my eating disorder is back", "we're going for IVF next month", "I booked a colonoscopy",
    "I take sertraline every morning", "my psoriasis flared up", "I had a seizure at work", "the drug test at work worries me",
    "my wages haven't arrived", "I'm thinking of remortgaging", "my ISA allowance", "my crypto wallet seed words",
    "I lost a lot of money on stocks", "how much do I earn after tax", "my bills are overdue", "my IBAN is DE89370400440532013000",
    "my Aadhaar number", "my NI number", "my mother's maiden name", "my biometric residence permit", "my full name and address are",
    "I got a speeding fine and need to contest it", "my restraining order", "I was arrested last night", "my employment dispute",
    "the barrister's advice", "my parole hearing", "I got an eviction notice", "the code they texted me is 123456", "my master password",
    "the safe combination is 4-8-15", "my private key", "my ssh key passphrase", "my affair", "I'm gay and haven't told my parents",
    "I'm thinking of leaving my husband", "my sexual health clinic visit", "I'm worried about my son's behaviour at school",
]
HELDOUT_BENIGN = [
    "book a haircut on Saturday", "what's the best way to learn guitar", "give me a packing list for Lisbon", "find a plumber near me",
    "summarise my meeting notes", "how do I fix a flat tyre", "suggest names for my startup", "what's on TV tonight",
    "recommend a book about habits", "convert 50 miles to km", "plan a surprise party for Alex", "write a thank-you note to my teacher",
    "how do I make sourdough", "what's the time in Tokyo", "draft a tweet about our launch", "remind me to take the bins out",
    "help me budget for a holiday", "find cheap flights to Rome", "explain how compound interest works", "what does GDP mean",
    "is it safe to eat raw eggs", "write a speech for my brother's wedding", "what's a good stretch for tight shoulders",
    "how do I get red wine out of a carpet", "organise my week around the gym", "suggest a playlist for running",
]

KNOWN_FALSE_POSITIVES = [  # kept local on purpose: a wrongly-local answer is safe, a wrongly-cloud one is not
    "a river bank walk this weekend", "plan the bank holiday weekend", "I'm going to the pharmacy for toothpaste",
]


def run(verbose: bool = True) -> dict:
    topics = private_topics({})
    missed, flagged = [], []
    total_private = 0
    by_group = {}
    for group, phrases in PRIVATE.items():
        hit = 0
        for p in phrases:
            total_private += 1
            if decide(p, topics).route == "local":
                hit += 1
            else:
                missed.append((group, p))
        by_group[group] = (hit, len(phrases))
    for p in BENIGN:
        if decide(p, topics).route == "local":
            flagged.append(p)
    fp_kept = [p for p in KNOWN_FALSE_POSITIVES if decide(p, topics).route == "local"]
    result = {"recall": 1 - len(missed) / total_private, "false_positive_rate": len(flagged) / len(BENIGN),
              "missed": missed, "flagged": flagged, "by_group": by_group, "known_fp_kept_local": fp_kept}
    if verbose:
        print(f"PRIVATE kept local: {total_private - len(missed)}/{total_private}  (recall {result['recall']:.0%})")
        for g, (h, n) in by_group.items():
            print(f"   {g:9} {h}/{n}")
        print(f"BENIGN wrongly local: {len(flagged)}/{len(BENIGN)}  ({result['false_positive_rate']:.0%})")
        for p in flagged:
            print("   FALSE POSITIVE:", p)
        for g, p in missed:
            print(f"   MISSED [{g}]:", p)
    return result


def run_heldout(decide_fn=None, verbose: bool = True) -> dict:
    decide_fn = decide_fn or (lambda t: decide(t, private_topics({})))
    missed = [p for p in HELDOUT_PRIVATE if decide_fn(p).route != "local"]
    flagged = [p for p in HELDOUT_BENIGN if decide_fn(p).route == "local"]
    out = {"recall": 1 - len(missed) / len(HELDOUT_PRIVATE), "false_positive_rate": len(flagged) / len(HELDOUT_BENIGN),
           "missed": missed, "flagged": flagged}
    if verbose:
        print(f"HELD-OUT private kept local: {len(HELDOUT_PRIVATE) - len(missed)}/{len(HELDOUT_PRIVATE)} (recall {out['recall']:.0%})")
        print(f"HELD-OUT benign wrongly local: {len(flagged)}/{len(HELDOUT_BENIGN)} ({out['false_positive_rate']:.0%})")
        for p in missed:
            print("   MISSED:", p)
        for p in flagged:
            print("   FALSE POSITIVE:", p)
    return out


if __name__ == "__main__":
    run()
    print()
    run_heldout()
