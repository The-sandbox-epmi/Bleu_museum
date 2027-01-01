# Lessons

Read before each task. One line each: date, what happened, cause, **rule**. 20 lines at most: merge the ones that say the same, remove the old ones. The owner can change any line.

- 2026-12-29: the gallery was sometimes empty in Safari, because the script started before the styles. **Load a page many times in WebKit, not once.**
- 2026-12-29: a new test failed although the site was right: the test data had a poem about that work. **When a new test fails, look at what the page really shows before changing the code.**
- 2026-12-29: Escape closed the whole profile and lost the typed text. **Try each form with Escape, with and without text in it.**
- 2026-12-31: agents answered "no change" for hours, because a goal had no end. **Every goal gets a finish line. Nothing left to do: stop.**
- 2026-12-31: a new poem was in "For you" but not on the main wall, where the owner was looking. **Ask or check which page the owner means, and test from the page the site opens on.**
- 2026-12-31: a browser test failed one time in three: closing a window goes Back a moment later, and that closed the next one. **After closing a window in `tests/page.js`, wait for `location.hash === ''` too.**
- 2027-01-01: the news opened a comment and the whole viewer slid up: `scrollIntoView` also scrolls what has `overflow: hidden`. The tests passed, a picture showed it. **Look at the page after a jump, and use `overflow: clip` on what must stay still.**
- **A new function had the name of an old one, twice:** Python keeps the last one without a word, and the search broke. Look for the name first; a test refuses doubles now.
- 2027-01-01: a private note typed without a line was sent later as the next person who logged in. **What waits to be sent carries the name of who typed it, and is forgotten when someone else comes.**
- 2027-01-01: a test failed 2 times in 15, and 60 repeats couldn't show why: the viewer's close event came late and put the old title back. **Can't repeat it? Make the event you suspect late on purpose, with the old line and with the new one.**
- 2027-01-01: 8 of the 13 findings came from what happens **while** something is sent or asked: you leave, press again, reload. **For each thing that waits for the server, try the three: leave the page, press the button again, reload.**
- 2027-01-01: a link between two things was made by a second request, and was lost when you left between the two. **One action, one request.**
- 2027-01-01: a fix for "you left while it was sent" made a poem you could post twice: the form you came back to didn't know about the first one. **What is being sent belongs to the page, not to its form: see `onItsWay()`.**
