This is a [Next.js](https://nextjs.org) project bootstrapped with [`create-next-app`](https://nextjs.org/docs/app/api-reference/cli/create-next-app).

## Getting Started

First, run the development server:

```bash
npm run dev
# or
yarn dev
# or
pnpm dev
# or
bun dev
```

Open [http://localhost:3000](http://localhost:3000) with your browser to see the result.

You can start editing the page by modifying `app/page.tsx`. The page auto-updates as you edit the file.

This project uses [`next/font`](https://nextjs.org/docs/app/building-your-application/optimizing/fonts) to automatically optimize and load [Geist](https://vercel.com/font), a new font family for Vercel.

## Settings

| Variable | Description |
|----------|-------------|
| `MONGO_URI`, `MONGO_DB_NAME` | The database the frontend and the NLP API write to. |
| `ANALYTICS_BASE_PATH` | Build-time setting, for example `/analytics`: serve the dashboard under that path so one address can hold it next to another app. Unset = at the root, as before. |
| `NEXT_PUBLIC_STATUS_URL` | Build-time setting, for example `/`: shows a Status / Analytics tab pair in the header that links to another app (the monitor's status page). Unset = no tabs, as before. |
| `NEXT_OUTPUT` | Build-time setting: `standalone` makes `next build` produce a self-contained server for a container image. Unset builds as before. |
| `HTTP_BASIC_AUTH` | `user:password` of the dashboard (a colon in the password is fine). Required: without it every page answers 503, because the dashboard shows what users typed. |

## Demo data

`demo/demoData.mjs` writes clearly labelled synthetic records (invented questions, searches, thumbs, comments, errors,
agreements given and declined), each with `demo: true`, so a demo shows how the dashboard, the comment list and the XLSX
download look. The pages show a "DEMO DATA" banner and the downloads a Notice sheet and a `demo` column while such records
exist.

```bash
MONGO_URI=... MONGO_DB_NAME=... node demo/demoData.mjs generate [--days 28] [--seed 1]   # replaces earlier demo records
MONGO_URI=... MONGO_DB_NAME=... node demo/demoData.mjs status                           # demo and other records per collection
MONGO_URI=... MONGO_DB_NAME=... node demo/demoData.mjs remove                           # deletes exactly the demo records
```

`generate` refuses a database that holds records that are not demo data (real data) unless `--force` is given: demo data is
never mixed with real records. Use a database of its own for the demo.

## What it stores

Nothing. The dashboard only reads the frontend's MongoDB collections and writes no record, file or log of its own, so it has no disk limit to enforce (the limit, `LOG_DISK_LIMIT`, belongs to the stores that keep records: the frontend's and the NLP API's). The XLSX export is made in memory and sent.

## Tests

```bash
pnpm test
```

Unit tests of the dashboard's logic (`vitest`, Node environment, no browser and no database) live
in `tests/`; `@/` resolves to `src/`.

## Learn More

To learn more about Next.js, take a look at the following resources:

- [Next.js Documentation](https://nextjs.org/docs) - learn about Next.js features and API.
- [Learn Next.js](https://nextjs.org/learn) - an interactive Next.js tutorial.

You can check out [the Next.js GitHub repository](https://github.com/vercel/next.js) - your feedback and contributions are welcome!

## Deploy on Vercel

The easiest way to deploy your Next.js app is to use the [Vercel Platform](https://vercel.com/new?utm_medium=default-template&filter=next.js&utm_source=create-next-app&utm_campaign=create-next-app-readme) from the creators of Next.js.

Check out our [Next.js deployment documentation](https://nextjs.org/docs/app/building-your-application/deploying) for more details.
