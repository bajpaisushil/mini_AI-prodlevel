# Online demo

**[localai-reliability-lab.vercel.app](https://localai-reliability-lab.vercel.app)**

Code: [`web/demo`](../web/demo), [`web/src/api/demo.ts`](../web/src/api/demo.ts). Settings: [`vercel.json`](../vercel.json)

## What it is

The lab itself does not belong on the internet: it needs Ollama and several gigabytes of memory, and it has no login.
The demo is its web interface with **recorded answers**. The pages are the same, but every request is answered from a
recording of the real API. No model runs, nothing is stored, and nothing costs money.

The same on your own computer:

```bash
make demo     # http://127.0.0.1:4173, needs only Node.js
```

| Works | Does not work |
|---|---|
| All eleven pages, as each of the five users, with exactly what the server showed to this user | Asking your own questions |
| The 100 golden questions with the eight pipelines that answered them, with sources, times and every step | Uploading and deleting documents |
| Comparing searches and test runs, looking at single attacks, downloading reports | Starting test runs, attacks and benchmarks |

Whatever does not work says so, and why.

## How it works

1. **Record.** [`record.ts`](../web/demo/record.ts) asks a running lab everything that the pages can ask, as every user,
   and keeps the status and the content of each response, refusals included. That is about 3,100 requests with 2,200
   different responses.
2. **Unpack.** The recording has 21 MB, but the same passages appear in it again and again, so it only takes 350 KB in the
   repository. The build turns it into one small file per response, and a page loads only what it shows.
3. **Replay.** All requests of the web interface pass through one function. In the demo it leads to
   [`demo.ts`](../web/src/api/demo.ts) instead of the network, so no page has to know the difference. The normal build
   does not contain the demo.

The answers in the playground are those of the latest test run of each pipeline. They appear faster than the model wrote
them. The times next to them are the measured ones.

## Put your own copy online with Vercel

[`vercel.json`](../vercel.json) contains all settings. The free plan is enough for a personal project.

1. Sign in at [vercel.com](https://vercel.com) with GitHub.
2. Choose **New Project** and select the repository. If it is not in the list, choose **Adjust GitHub App Permissions**
   and give Vercel access to it.
3. Choose **Deploy** without changing anything, even if a framework such as FastAPI is suggested. The file decides.

The page is online after about a minute. From then on, every push to `main` updates it, and every pull request gets a
preview with its own address.

[`.vercelignore`](../.vercelignore) leaves only the web interface, because the Python program would find no Ollama there.

## Record it again

This is necessary when the API has changed, or when a page asks for something new and the demo says "not recorded".

```bash
uv run lab serve                                 # in one terminal
cd web && node demo/record.ts                    # in another, takes about a minute
npm run build:demo && npm run preview:demo       # look at the result
```

The recorder takes the test runs that it finds. Those that come with the project contain every answer, but not the steps
behind it, so "Inspect every step" is missing then. If the runs were made on the same computer, a second server can show
their steps:

```bash
LAB_DATA_DIR=data/workspaces/<name> uv run lab serve --port 8001
cd web && node demo/record.ts http://127.0.0.1:8000 http://127.0.0.1:8001
```

**Look before you publish.** A recording contains everything that the five users can see, including your own questions and
the documents that you have uploaded.
