"""Generate the synthetic sample documents. All text was written for this project."""

from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

OUTPUT = Path(__file__).parent.parent / "examples" / "documents"

LECTURE = [
    (
        "Queues and back pressure",
        [
            "A queue separates the moment work arrives from the moment it is performed. The "
            "producer only has to store a message, so a slow consumer no longer slows it down.",
            "This does not remove the need for capacity. If messages arrive faster than they are "
            "processed for a long time, the backlog grows without limit. The age of the oldest "
            "message is therefore a better health signal than the length of the queue.",
        ],
    ),
    (
        "Delivery guarantees",
        [
            "Most distributed queues promise at-least-once delivery. A consumer can finish its "
            "work and crash before acknowledging the message, and the queue must then deliver "
            "the message again because it cannot know that the work was done.",
            "Consumers handle this by being idempotent. Processing the same message twice must "
            "leave the system in the same state as processing it once.",
        ],
    ),
    (
        "Leases and fencing",
        [
            "A lease gives one worker the right to process a job for a limited time. When the "
            "worker disappears, the lease expires and another worker can take over.",
            "A paused worker may wake up after its lease has expired. A fencing token, checked "
            "when the result is published, prevents it from overwriting newer work.",
        ],
    ),
]

NOTES = """Study notes: reading a system diagram

Start with the data, not the boxes. Ask where each piece of information is created, where it \
is stored, and who is allowed to change it.

Next, follow a single request from beginning to end. At every arrow, ask what happens when the \
other side is slow, unavailable, or answers twice.

Finally, look for state that lives in two places. Two copies of the same fact will disagree at \
some point, so the design should say which copy is right.
"""


def main() -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    styles = getSampleStyleSheet()
    story = []
    for index, (title, paragraphs) in enumerate(LECTURE):
        if index:
            story.append(PageBreak())
        story.append(Paragraph(title, styles["Heading1"]))
        for text in paragraphs:
            story += [Paragraph(text, styles["BodyText"]), Spacer(1, 12)]
    # "invariant" leaves out timestamps, so regenerating gives identical bytes.
    SimpleDocTemplate(
        str(OUTPUT / "lecture-queues.pdf"),
        pagesize=A4,
        title="Queues, delivery and leases",
        author="KnowledgeFlow sample",
        invariant=1,
    ).build(story)
    (OUTPUT / "study-notes.txt").write_text(NOTES, encoding="utf-8")
    print(f"wrote samples to {OUTPUT}")


if __name__ == "__main__":
    main()
