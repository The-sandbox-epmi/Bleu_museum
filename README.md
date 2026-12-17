 # Bleu_museum

This is my personal SOC project devolepped in The SandBox .

The goal of this project is to try security implementations and to architect and build a solid SOC.

The first step is to create the defended org. In this case it's a gallery application that makes art more accessible while protecting the artists. This project uses the MET Open Access art collection.

The second phase will be building a log-monitoring app.

To the members of The SandBox: if you're reading this and you're curious about the project, please don't hesitate to contact me @fadi-ri.



## Run it

You need Python 3 (standard library only, nothing to install).

```
git clone https://github.com/metmuseum/openaccess.git   # the Met's CSV (big, Git LFS)
python3 server.py                                        # first run builds met.db (~30 s)
```

Then open http://localhost:8765. Run the tests with `python3 -m unittest discover tests`.

## What it does

- **Gallery:** search the Met's public-domain works (with artist suggestions as you type), filter by department and period, shuffle, slideshow (F for full screen), zoom (pinch on phones, swipe for the next work). Searches and works have their own links (`?q=cat`, `#work/436535`), and Back closes the viewer.
- **Accounts:** profiles, collections (public or private) with drag-to-reorder, your own uploaded pictures with captions (cleaned of hidden GPS data before upload). Settings lists your **devices logged in** (log out any one), and has **Download my data** (a JSON copy) and **Log out everywhere**. Each login shows the one before, so a stranger's stands out.
- **For you:** a feed that learns from what you save, open and mark "Not interested", and says why it shows each work.
- **Security:** see [SECURITY.md](SECURITY.md) for the controls and the audit log (`logs/auth.log`, JSON lines ready for a SIEM).
