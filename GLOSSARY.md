# MustTry

A hyper-local food finder that shows the must-try places near you and the dishes to order there. It exists because map apps rank places by rating, not by whether they are worth your visit.

## Language

**Spot**:
One physical place to eat that has been through **Approval**. It is live until the owner closes it, and a closed Spot keeps its history. Each branch of a chain is its own Spot, and every Spot has at least one **Must-try Dish**.
_Avoid_: Restaurant, eatery, brand, listing

**Must-try Dish**:
A dish worth ordering at one particular **Spot**. The same dish at another branch is a separate claim.
_Avoid_: Popular item, menu item

**Vouch**:
One person's claim, from one source, that one place is worth trying. Recommending at least one dish there is enough, even if the rest of the opinion is mixed. Its praise is **strong** when it goes beyond "good", and otherwise **weak**. A weak Vouch is turned away, unless Claude was unsure and leaves it to the owner. A Vouch alone never makes a place public.
_Avoid_: Review, rating, mention, recommendation

**Criticism**:
One person's claim, from one source, that one place is not worth trying. It stays private and only gives the owner a reason to re-check a **Spot**.
_Avoid_: Negative vouch, bad review, downvote

**Voucher**:
The person who makes a **Vouch**. Popularity is counted in distinct Vouchers, never in Vouches. All unnamed people in one source count together as one Voucher.
_Avoid_: Author, reviewer, user

**Stand-in**:
The placeholder, such as `PERSON_1`, that replaces a person's name in one note. It means nothing outside that note.
_Avoid_: Alias, pseudonym, token

**Label**:
A short tag shown on a **Spot**: Famous, Hidden gem, Best value or Pricey. The owner has the final say on it, and it is never negative about the place.
_Avoid_: Tier, score, category

**Famous** / **Hidden gem**:
Two opposite **Labels**; a **Spot** has at most one. Famous means widely known across the city; Hidden gem means mostly known to locals.
_Avoid_: Popular, underrated, overrated

**Best value** / **Pricey**:
Two opposite **Labels**; a **Spot** has at most one. Best value means better than you'd expect at its price; Pricey means it costs clearly more than similar places but is still worth it.
_Avoid_: Cheap, expensive, overpriced

**Suggested Label**:
A **Label** proposed by a friend along with their **Vouch**. It becomes the Spot's Label only when the owner accepts or alters it.
_Avoid_: Draft label, vote

**Approval**:
The owner's decision that a vouched place is worthy and goes live as a **Spot**. It does not mean the owner has eaten there.
_Avoid_: Verification, moderation

**Phone Book**:
The private list of places known to exist, used to locate and tell apart vouched places. Being in the Phone Book says nothing about being worth trying.
_Avoid_: Reference data, directory, catalogue

**Candidate**:
One person's claim about one place, as read from a note, after the automatic checks. It waits for the owner's decision or is rejected with a reason. A newer reading of the same note supersedes it, unless the owner has already decided. If approved, it becomes a new **Spot** or adds a **Vouch** to an existing one. **Criticism** of a live Spot is kept against that Spot instead.
_Avoid_: Draft spot, submission, lead
