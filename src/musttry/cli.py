"""The `musttry` command line."""

import argparse
import os
import signal
import sys
from pathlib import Path
from uuid import UUID

import psycopg

from musttry.decide import (
    SHORT_ID,
    Found,
    Pin,
    SimilarSpot,
    approve_match,
    approve_new,
    check_reason,
    choose_spot,
    find_candidate,
    flag_recheck,
    metres_between,
    parse_pin,
    reject,
    similar_spots,
    vouch_result,
)
from musttry.errors import MusttryError, safe_message
from musttry.gate import make_candidates, rejected_counts, superseded_count, waiting_candidates
from musttry.ingest import Note, draft_file, read_note, save_note, write_draft
from musttry.load import Answer, read_answer, save_answer
from musttry.locate import (
    CREDIT,
    SearchFailed,
    Suggestion,
    choose_pin,
    compare_with_areas,
    find_areas,
    may_be_cut_short,
    suggest_pins,
)
from musttry.people import parse_people
from musttry.replay import (
    Difference,
    about_to_supersede,
    differences,
    lock_note,
    supersede_undecided,
)
from musttry.runs import logged_run, recent_runs
from musttry.score import (
    RUNS,
    Result,
    Score,
    read_test_set,
    refuse_unless_passed,
    save_score,
    score_runs,
)
from musttry.spots import (
    Spot,
    change_labels,
    close_spot,
    find_spot,
    live_spots,
    move_pin,
    set_labels,
)

FAILED = 1
STOPPED = 130  # what shells report after Ctrl-C
SHORTEST_SECRET = 32


def main() -> int:
    args = _parse_args()
    # Python already turns Ctrl-C into KeyboardInterrupt. Treat a polite kill, and closing the
    # terminal window, the same way.
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    signal.signal(signal.SIGHUP, signal.default_int_handler)
    try:
        with connect() as conn:
            args.run(conn, args)
    except KeyboardInterrupt as stop:
        # The stop may have landed just after the save, so point to the log for the truth.
        print(f"musttry: {safe_message(stop)}; check `musttry status`", file=sys.stderr)
        return STOPPED
    except Exception as error:
        print(f"musttry: {safe_message(error)}", file=sys.stderr)
        return FAILED
    return 0


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="musttry")
    commands = parser.add_subparsers(required=True)

    ingest = commands.add_parser("ingest", help="save a pasted note as a permanent copy")
    ingest.add_argument("note", type=Path, help="text file holding the note")
    ingest.add_argument("--source", required=True, metavar="LINK", help="where it was posted")
    ingest.add_argument("--posted-on", metavar="YYYY-MM-DD", help="when it was posted, if known")
    ingest.add_argument("--people", metavar="NAME,NAME", help="everyone named in the note")
    ingest.add_argument(
        "--keep",
        action="append",
        default=[],
        metavar="PLACE",
        help="a place name that contains a person's name, such as \"Ravi's Dosa\"",
    )
    ingest.add_argument(
        "--preview", action="store_true", help="show the cleaned text, and save nothing"
    )
    ingest.set_defaults(run=_ingest)

    load = commands.add_parser(
        "load", help="save Claude's answer about a note, and check its claims"
    )
    load.add_argument("answer", type=Path, help="answer file written by /extract-vouches")
    load.set_defaults(run=_load)

    score = commands.add_parser("score", help="measure an extractor version on labelled notes")
    score.add_argument("test_set", type=Path, help="folder with labels.json and notes/")
    score.add_argument(
        "run_folders", type=Path, nargs=RUNS, metavar="RUN", help="folder of answers from one run"
    )
    score.set_defaults(run=_score)

    review = commands.add_parser(
        "review", help="approve a waiting Candidate, or match it to a Spot"
    )
    review.add_argument("candidate", metavar="ID", help="its ID, as shown by `musttry status`")
    review.add_argument(
        "--pin",
        metavar="LAT,LON",
        help="where it is, such as 12.9661,77.7169; leave it out to see suggestions",
    )
    review.add_argument(
        "--dish",
        action="append",
        default=[],
        metavar="DISH",
        help="a dish the note doesn't name; repeat it for more",
    )
    review.set_defaults(run=_review)

    rejection = commands.add_parser("reject", help="turn a waiting Candidate away, for good")
    rejection.add_argument("candidate", metavar="ID", help="its ID, as shown by `musttry status`")
    rejection.add_argument("reason", metavar="REASON", help="such as not_must_try; see the README")
    rejection.set_defaults(run=_reject)

    recheck = commands.add_parser(
        "recheck", help="keep Criticism privately, as a reason to re-check a live Spot"
    )
    recheck.add_argument("candidate", metavar="ID", help="its ID, as shown by `musttry status`")
    recheck.set_defaults(run=_recheck)

    spots = commands.add_parser("spots", help="show the live Spots")
    spots.set_defaults(run=_spots)

    label = commands.add_parser("label", help="set or remove a live Spot's Labels")
    label.add_argument("spot", metavar="ID", help="its ID, as shown by `musttry spots`")
    label.add_argument(
        "labels",
        nargs="*",
        metavar="LABEL",
        help="famous or hidden_gem, best_value or pricey; each replaces its opposite",
    )
    label.add_argument(
        "--remove",
        action="append",
        default=[],
        metavar="LABEL",
        help="make it unknown again; repeat it for more",
    )
    label.set_defaults(run=_label)

    move = commands.add_parser("move-pin", help="correct where a live Spot is")
    move.add_argument("spot", metavar="ID", help="its ID, as shown by `musttry spots`")
    move.add_argument("pin", metavar="LAT,LON", help="the right place, such as 12.9661,77.7169")
    move.set_defaults(run=_move_pin)

    close = commands.add_parser("close", help="take a live Spot off the map, for good")
    close.add_argument("spot", metavar="ID", help="its ID, as shown by `musttry spots`")
    close.set_defaults(run=_close)

    status = commands.add_parser("status", help="show recent runs and Candidates")
    status.set_defaults(run=_status)

    args, extra = parser.parse_known_args()
    if extra:
        # argparse would print the extra words, and here they are often people's names.
        parser.error("extra words after the command; put quotes around anything with spaces")
    return args


def connect() -> psycopg.Connection:
    url = os.environ.get("MUSTTRY_DATABASE_URL")
    if not url:
        raise MusttryError("MUSTTRY_DATABASE_URL isn't set; see the README")
    try:
        conn = psycopg.connect(url, autocommit=True, connect_timeout=10)
    except psycopg.Error:
        # The driver's own message can repeat parts of the connection string.
        raise MusttryError("can't reach the database; is it running?") from None
    try:
        # Postgres writes a refused row, note text included, to its own log. Stop that here.
        conn.execute("set log_min_messages = fatal")
    except psycopg.Error:
        conn.close()
        raise MusttryError("can't stop the database from logging note text") from None
    return conn


def _ingest(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    people = parse_people(args.people)
    if args.preview:  # only looks, so it isn't logged as a run (D44)
        _show(*read_note(args.note, args.source, args.posted_on, people, args.keep, secret=""))
        return
    folder = Path(os.environ.get("MUSTTRY_CLEANED_DIR") or "cleaned")
    with draft_file(folder) as draft:
        with logged_run(conn, "ingest") as (run_id, counts):
            secret = _hash_secret() if people else ""
            note, leftovers = read_note(
                args.note, args.source, args.posted_on, people, args.keep, secret
            )
            _confirm(note, leftovers)
            raw_note_id, saved = save_note(conn, run_id, note)
            write_draft(draft, note.text)
            counts.update(saved=int(saved), duplicate=int(not saved))
        # Only now is the note committed. A stop before this line costs a file, which running
        # the command again puts back; it never leaves a file for a note that isn't saved.
        cleaned_file = draft.replace(folder / f"{raw_note_id}.txt")
    print(f"Cleaned note: {cleaned_file}")
    if not saved:
        detail = ", including its posted date" if note.posted_on else ""
        print(f"This note was already saved. Nothing changed{detail}.")
        return
    print("Saved 1 new raw note.")
    if note.posted_on is None:
        print("Its posted date is unknown, and can't be added later. Use --posted-on next time.")


def _load(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    with logged_run(conn, "load") as (run_id, counts):
        answer = read_answer(args.answer)
        refuse_unless_passed(conn, answer.extractor_version)
        _confirm_answer(answer, about_to_supersede(conn, answer))
        lock_note(conn, answer.raw_note_id)  # only now, so a slow yes holds nobody up
        saved = save_answer(conn, run_id, answer)
        states = make_candidates(conn, run_id, answer)
        superseded = supersede_undecided(conn, run_id, answer.raw_note_id)
        differing = differences(conn, answer.raw_note_id)
        counts.update(
            saved=int(saved),
            duplicate=int(not saved),
            claims=len(answer.items),
            candidates=states.total(),
            pending=states["pending"],
            needs_dish=states["needs_dish"],
            rejected=states["rejected"],
            superseded=superseded,
            differences=len(differing),
        )
    if saved:
        print("Saved 1 new answer.")
    elif states:
        print("This answer was already saved, but some of its claims had no Candidate yet.")
    elif superseded:
        print("This answer was already saved, but older Candidates were still waiting.")
    else:
        print("This answer was already saved. Nothing changed.")
        return
    print(
        f"{_count(states.total(), 'new Candidate')}: "
        f"{states['pending']} pending, {states['needs_dish']} waiting for a dish, "
        f"{states['rejected']} rejected"
    )
    if superseded:
        print(f"Superseded {_count(superseded, 'older Candidate')}, which stay in the database.")
    _show_differences(differing)


def _score(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    with logged_run(conn, "score") as (run_id, counts):
        score = score_runs(read_test_set(args.test_set), args.run_folders)
        saved = save_score(conn, run_id, score)
        counts.update(
            saved=int(saved),
            duplicate=int(not saved),
            mentions=score.mentions,
            passed=int(score.passed),
        )
    _show_score(score)
    print("Saved 1 new score." if saved else "This score was already saved. Nothing changed.")
    if not score.passed:  # the run worked, so it is logged as such, but nobody should miss this
        raise MusttryError("this version didn't pass, so `musttry load` will refuse it")


def _show_score(score: Score) -> None:
    print(f"Extractor: {score.extractor_version}")
    print(f"Labelled mentions: {score.mentions}")
    if score.without_strength:
        print(f"Vouches with no strength label, so not scored on it: {score.without_strength}")
    print(f"{'':<33}{'worst run':<16}{'95% range':<13}{'3 runs':<13}{'pass mark':<11}")
    for result in score.results:
        print(_score_line(result))
    if score.disagreements:
        print("\nWhere Claude and the labels disagree (private, don't paste this anywhere public):")
        for line in score.disagreements:
            print(f"  {_visible(line)}")
    print(f"\n{score.extractor_version}: {'PASSED' if score.passed else 'NOT PASSED'}")


def _score_line(result: Result) -> str:
    measure, worst = result.measure, result.worst
    share = "unknown" if worst.share is None else f"{worst.share:.2f}"
    limit = "-"
    if measure.pass_mark is not None:
        limit = f"{'<=' if measure.lower_is_better else '>='} {measure.pass_mark:.2f}"
    verdict = {True: "ok", False: "FAILED", None: ""}[result.passed]
    return (
        f"{measure.title:<33}{f'{share} ({worst.hits}/{worst.total})':<16}"
        f"{_from_to(worst.error_range):<13}{_from_to(result.spread):<13}{limit:<11}{verdict}"
    ).rstrip()


def _from_to(ends: tuple[float, float] | None) -> str:
    return "unknown" if ends is None else f"{ends[0]:.2f}-{ends[1]:.2f}"


def _count(number: int, thing: str) -> str:
    return f"{number} {thing}{'' if number == 1 else 's'}"


def _show_differences(found: list[Difference]) -> None:
    if not found:
        return
    print(f"\nThe newest reading differs from {len(found)} of your decisions, which stand:")
    for difference in found:
        old, new = difference.decided.reading, difference.newest
        what = "not in the newest answer"
        if new is not None:
            what = "; ".join(
                f"{field}: {_value(getattr(old, field))} -> {_value(getattr(new, field))}"
                for field in difference.changed
            )
        reason = difference.decided.reject_reason
        kept = "kept as Criticism" if difference.decided.state == "flagged" else "approved"
        decision = f"rejected as {reason}" if reason else kept
        line = f"{_where(old.place, old.area)}: {decision}; {what}"
        print(f"  {_short(difference.decided.candidate_id)}  {_one_line(line)}")


def _value(value: object) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return ", ".join(value) or "none"
    return "unknown" if value is None else str(value)


def _confirm_answer(answer: Answer, replaced: list[tuple[str, int]]) -> None:
    # A skill can ask for a model but can't be sure it got it, so the owner has the last word.
    print(f"Extractor: {answer.extractor_version}")
    print(f"Claims: {len(answer.items)}")
    for version, number in replaced:
        print(f"{_count(number, 'undecided Candidate')} from {version} will be superseded")
    _ask(f"Did {answer.model} write this answer? [y/N] ")


def _review(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    suggestions, areas = _suggest(conn, args.candidate) if args.pin is None else ([], None)
    with logged_run(conn, "review") as (run_id, counts):
        pin = None if args.pin is None else parse_pin(args.pin)
        added = [" ".join(dish.split()) for dish in args.dish]
        candidate = find_candidate(conn, args.candidate)
        spot = None
        if candidate.waiting:  # otherwise there is nothing to confirm, only to explain
            if candidate.clear_criticism:
                raise MusttryError(
                    "this is Criticism, so it can't go live; keep it with `musttry recheck`, or"
                    " reject it"
                )
            _show_candidate(candidate)
            if candidate.stance != "vouch":
                print(f"Claude read this as {candidate.stance}. Approving it counts it as a Vouch.")
                print("If it is Criticism of a live Spot, stop and use `musttry recheck` instead.")
            if added:
                print(f"You add: {_one_line(', '.join(added))}")
            if pin is None:
                pin = _choose_pin(suggestions)
            print(f"Check the pin: {pin.map_link}")
            _show_areas(conn, candidate.area, pin, areas)
            spot = _choose_spot(similar_spots(conn, candidate.place, pin))
            if spot is None:
                _ask("Put it live as a new Spot? This can't be undone. [y/N] ")
            else:
                _confirm_match(candidate, spot)
        if spot is None:
            approved = approve_new(conn, run_id, candidate.candidate_id, pin, added)
            vouched = approved
        else:
            approved = approve_match(conn, run_id, candidate.candidate_id, spot.spot_id, added)
            is_a_vouch, vouchers = vouch_result(conn, candidate.candidate_id, spot.spot_id)
            vouched = approved and is_a_vouch
        counts.update(
            approved=int(approved),
            duplicate=int(not approved),
            spots=int(approved and spot is None),
            vouches=int(vouched),
        )
    if not approved:
        print("You already approved this Candidate. Nothing changed, including its pin and dishes.")
    elif spot is None:
        print("Approved: 1 new Spot is live, with its first Vouch.")
    elif vouched:
        print(f"Approved: 1 Vouch added. The Spot now has {_count(vouchers, 'Voucher')}.")
    else:
        print(
            "Approved, but no Vouch added: this person already vouched for the Spot in this source."
            f" It still has {_count(vouchers, 'Voucher')}."
        )


def _choose_spot(similar: list[SimilarSpot]) -> SimilarSpot | None:
    """Ask only when something looks alike. None means a new Spot."""
    if not similar:
        return None
    _show_similar(similar)
    typed = _answer("Type its number, or `new` if it's another place: ")
    return None if typed.lower() == "new" else choose_spot(typed, similar)


def _show_similar(similar: list[SimilarSpot]) -> None:
    print("Is it one of these live Spots?")
    for number, spot in enumerate(similar, start=1):
        away = "" if spot.metres is None else f", {spot.metres:.0f} m away"
        print(f"  {number}. {_one_line(_where(spot.name, spot.area))}{away}")
        print(f"     Landmark: {_one_line(_value(spot.landmark))}")
        _show_dishes_and_price(spot)
        print(f"     {spot.pin.map_link}")


def _confirm_match(candidate: Found, spot: SimilarSpot) -> None:
    print("The Spot keeps its own name, area and pin, and gains any dish it doesn't have yet.")
    if spot.price_inr is None and candidate.price_inr is not None:
        print("Its price was unknown, so it takes this one.")
    elif candidate.price_inr is not None:
        print("It keeps its own price too.")
    if spot.landmark is None and candidate.landmark is not None:
        print("Its landmark was unknown, so it takes this one.")
    elif candidate.landmark is not None:
        print("It keeps its own landmark too.")
    _ask(f"Add this to {_one_line(spot.name)}? This can't be undone. [y/N] ")


def _show_areas(
    conn: psycopg.Connection, area: str | None, pin: Pin, found: list[Suggestion] | None
) -> None:
    """Warn about a pin that may be in the wrong place. The owner decides."""
    if area is None:
        print("The note gives no area to compare the pin with.")
        return
    name = _one_line(area)
    if found is None:
        print(f"The pin wasn't compared with {name}, because the area wasn't looked up.")
        return
    if not found:
        print(f"The pin wasn't compared with {name}: OpenStreetMap has no area with that name.")
        return
    places = compare_with_areas(conn, pin, found)
    if len(places) > 1:
        print(f"CAREFUL: {len(places)} places match {name}. Is the pin at the right one?")
    elif not places[0].has_the_pin:
        print(f"CAREFUL: the pin is far from {name}.")
    for place in places:
        here = " <- your pin" if place.has_the_pin else ""
        print(f"  {place.metres / 1000:.1f} km from {_one_line(place.display_name)}{here}")
    if may_be_cut_short(found):
        print(f"  There may be more places that match {name}.")
    print(CREDIT)


def _suggest(
    conn: psycopg.Connection, typed_id: str
) -> tuple[list[Suggestion], list[Suggestion] | None]:
    """Find pins for the place, and where its area is. None means the area wasn't looked up.

    Each search is a run of its own, so its answer is kept even if the owner then says no.
    """
    try:
        candidate = find_candidate(conn, typed_id)
    except MusttryError:  # the review looks again, says why and logs it
        return [], None
    if not candidate.waiting or candidate.clear_criticism:
        return [], None
    suggestions: list[Suggestion] = []
    try:
        with logged_run(conn, "locate") as (run_id, counts):
            suggestions, sent = suggest_pins(conn, run_id, candidate.place, candidate.area)
            counts.update(requests=int(sent), suggestions=len(suggestions))
    except MusttryError as error:  # the owner can still enter a pin
        print(f"musttry: no suggestions: {safe_message(error)}", file=sys.stderr)
        if isinstance(error, SearchFailed):  # don't ask again right away
            return [], None
    else:
        if not suggestions:
            print("The place search found nothing.")
    if candidate.area is None:
        return suggestions, None
    try:
        with logged_run(conn, "locate") as (run_id, counts):
            areas, sent = find_areas(conn, run_id, candidate.area)
            counts.update(requests=int(sent), areas=len(areas))
    except MusttryError as error:
        print(f"musttry: no area check: {safe_message(error)}", file=sys.stderr)
        return suggestions, None
    return suggestions, areas


def _choose_pin(suggestions: list[Suggestion]) -> Pin:
    if not suggestions:
        return choose_pin(_answer("Type the pin as latitude,longitude: "), suggestions)
    print("Suggested pins:")
    for number, suggestion in enumerate(suggestions, start=1):
        print(f"  {number}. {_one_line(suggestion.display_name)}")
        print(f"     {suggestion.pin.map_link}")
    print(CREDIT)
    return choose_pin(_answer("Type a number, or another pin as latitude,longitude: "), suggestions)


def _reject(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    with logged_run(conn, "reject") as (run_id, counts):
        check_reason(conn, args.reason)
        candidate = find_candidate(conn, args.candidate)
        if candidate.waiting:  # otherwise there is nothing to confirm, only to explain
            _show_candidate(candidate)
            _ask(f"Reject it as {args.reason}? This can't be undone. [y/N] ")
        rejected = reject(conn, run_id, candidate.candidate_id, args.reason)
        counts.update(rejected=int(rejected), duplicate=int(not rejected))
    if rejected:
        print("Rejected 1 Candidate.")
    else:
        print("You already rejected this Candidate for that reason. Nothing changed.")


def _recheck(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    with logged_run(conn, "recheck") as (run_id, counts):
        candidate = find_candidate(conn, args.candidate)
        spot_id = candidate.spot_id
        if candidate.waiting:  # otherwise there is nothing to confirm, only to explain
            similar = similar_spots(conn, candidate.place)
            if not similar:
                raise MusttryError("no live Spot has a name like that; you can reject it instead")
            _show_candidate(candidate)
            _show_similar(similar)
            spot = choose_spot(_answer("Type its number: "), similar)
            spot_id = spot.spot_id
            print("It stays private. The Spot stays live until you close it.")
            _ask(f"Keep this as Criticism of {_one_line(spot.name)}? This can't be undone. [y/N] ")
        flagged = flag_recheck(conn, run_id, candidate.candidate_id, spot_id)
        counts.update(flagged=int(flagged), duplicate=int(not flagged))
    if flagged:
        print("Kept 1 Criticism. `musttry spots` shows it beside the Spot.")
    else:
        print("You already kept this Criticism. Nothing changed.")


def _spots(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    """Only looks, so it isn't logged as a run (D44)."""
    spots = live_spots(conn)
    print(f"Live Spots: {len(spots)}")
    for spot in spots:
        print(f"  {_short(spot.spot_id)}  {_one_line(_where(spot.name, spot.area))}")
        _show_spot(spot)


def _show_spot(spot: Spot) -> None:
    print(f"     Landmark: {_one_line(_value(spot.landmark))}")
    print(f"     Labels: {spot.labels}")
    _show_dishes_and_price(spot)
    for quote in spot.criticisms:
        print(f'     Re-check: "{_one_line(quote)}"')


def _show_dishes_and_price(spot: Spot | SimilarSpot) -> None:
    kind = f" ({spot.price_kind})" if spot.price_kind else ""
    print(f"     Dishes: {_one_line(', '.join(spot.dishes))}")
    print(f"     Price: {_value(spot.price_inr)}{kind}; {_count(spot.vouchers, 'Voucher')}")


def _label(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    with logged_run(conn, "label") as (run_id, counts):
        if not args.labels and not args.remove:
            raise MusttryError("name a Label to set, or one to --remove")
        spot = find_spot(conn, args.spot)
        labels = change_labels(spot.labels, args.labels, args.remove)
        if labels != spot.labels:  # otherwise there is nothing to confirm
            print(f"Spot: {_one_line(_where(spot.name, spot.area))}")
            print(f"Labels: {spot.labels} -> {labels}")
            _ask("Save it? [y/N] ")
        changed = set_labels(conn, run_id, spot, labels)
        counts.update(labelled=int(changed), duplicate=int(not changed))
    print("Saved the Labels." if changed else "The Labels are already so. Nothing changed.")


def _move_pin(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    with logged_run(conn, "move-pin") as (run_id, counts):
        pin = parse_pin(args.pin)
        spot = find_spot(conn, args.spot)
        if spot.closed_at is None and pin != spot.pin:  # otherwise there is nothing to confirm
            print(f"Spot: {_one_line(_where(spot.name, spot.area))}")
            print(f"Landmark: {_one_line(_value(spot.landmark))}")
            print(f"Old pin: {spot.pin.map_link}")
            print(f"New pin: {pin.map_link}")
            _ask(f"Move it {metres_between(conn, spot.pin, pin):,.0f} m? [y/N] ")
        moved = move_pin(conn, run_id, spot, pin)
        counts.update(moved=int(moved), duplicate=int(not moved))
    print("Moved the pin." if moved else "The pin is already there. Nothing changed.")


def _close(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    with logged_run(conn, "close") as (run_id, counts):
        spot = find_spot(conn, args.spot)
        if spot.closed_at is None:  # otherwise there is nothing to confirm
            print(f"Spot: {_one_line(_where(spot.name, spot.area))}")
            _show_spot(spot)
            _ask("Take it off the map? This can't be undone. [y/N] ")
        closed = close_spot(conn, run_id, spot.spot_id)
        counts.update(closed=int(closed), duplicate=int(not closed))
    print("Closed 1 Spot. Its history stays." if closed else "Already closed. Nothing changed.")


def _show_candidate(candidate: Found) -> None:
    print(f"Place: {_one_line(_where(candidate.place, candidate.area))}")
    print(f"Landmark: {_one_line(_value(candidate.landmark))}")
    print(f"Stance: {candidate.stance}")
    print(f"Dishes: {_one_line(', '.join(candidate.dishes)) or 'none'}")
    kind = f" ({candidate.price_kind})" if candidate.price_kind else ""
    print(f"Price: {_value(candidate.price_inr)}{kind}")
    if candidate.unsure_reason:
        print(f"Unsure: {_one_line(candidate.unsure_reason)}")
    print(f"Quote: {_one_line(candidate.evidence)}")
    print(f"Source: {_one_line(candidate.source_id)}")


def _hash_secret() -> str:
    secret = os.environ.get("MUSTTRY_HASH_SECRET", "")
    if len(secret) < SHORTEST_SECRET:
        raise MusttryError(
            f"MUSTTRY_HASH_SECRET must be set, with at least {SHORTEST_SECRET} characters; "
            "see the README"
        )
    return secret


def _show(note: Note, leftovers: list[str]) -> None:
    print("--- Once saved, this text and link can't be changed ---")
    print(_visible(note.text))
    print("--- end ---")
    print(f"Link: {_visible(note.source_id)}")
    print(f"Posted: {note.posted_on or 'unknown'}")
    print(f"{len(note.people)} listed people were swapped out. Is any name still there?")
    if leftovers:
        print("Check these words, which may contain a listed name:", _visible(", ".join(leftovers)))


def _confirm(note: Note, leftovers: list[str]) -> None:
    _show(note, leftovers)
    _ask("Save it? [y/N] ")


def _ask(question: str) -> None:
    if _answer(question).lower() not in ("y", "yes"):
        raise MusttryError("not confirmed, so nothing was saved")


def _answer(question: str) -> str:
    try:
        return input(question).strip()
    except EOFError:
        return ""


def _visible(text: str) -> str:
    """Spell out hidden characters: some can hide a name from the person checking."""
    return "".join(c if c.isprintable() or c in "\n\t" else f"\\u{ord(c):04x}" for c in text)


def _where(place: str | None, area: str | None) -> str:
    return f"{place or 'place unknown'}, {area or 'area unknown'}"


def _short(candidate_id: UUID) -> str:
    return str(candidate_id)[:SHORT_ID]


def _one_line(text: str) -> str:
    """A line break in a claim could fake another entry."""
    return _visible(" ".join(text.split()))


def _status(conn: psycopg.Connection, args: argparse.Namespace) -> None:
    """Not logged as a run itself, so that looking doesn't push real runs off the list."""
    runs = recent_runs(conn)
    if not runs:
        print("No runs yet.")
    for run in runs:
        started = f"{run.started_at.astimezone():%Y-%m-%d %H:%M:%S}"
        print(f"{started}  {run.command:<8}  {run.status:<9}  {run.code_version:<18}  {run.result}")
    waiting = waiting_candidates(conn)
    print(f"\nWaiting Candidates: {len(waiting)}")
    for candidate in waiting:
        criticism = " (criticism)" if candidate.stance == "criticism" else ""
        unsure = f" (unsure: {candidate.unsure_reason})" if candidate.unsure_reason else ""
        line = _one_line(_where(candidate.place, candidate.area) + criticism + unsure)
        print(f"  {_short(candidate.candidate_id)}  {candidate.state:<10}  {line}")
    rejected = rejected_counts(conn)
    print(f"\nRejected: {sum(r.count for r in rejected)}")
    for r in rejected:
        print(f"  {r.count:>4}  {r.reason:<18}  {r.description}")
    print(f"\nSuperseded: {superseded_count(conn)}")
    _show_differences(differences(conn))
