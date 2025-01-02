import { MongoClient, Db, Collection } from "mongodb";

const MONGO_URI: string = process.env.MONGO_URI || "";
const MONGO_DB_NAME: string = process.env.MONGO_DB_NAME || "";
const MONGO_COLLECTION: string = process.env.MONGO_COLLECTION || "";

let client: MongoClient | null = null;
let db: Db | null = null;
let collection: Collection | null = null;

export async function connectToDatabase(): Promise<{
  client: MongoClient;
  db: Db;
  collection: Collection;
}> {
  if (!client) {
    client = await MongoClient.connect(MONGO_URI);

    console.log("Connected to MongoDB");

    db = client.db(MONGO_DB_NAME);
    collection = db.collection(MONGO_COLLECTION);
  }

  if (!db || !collection) {
    throw new Error("MongoDB connection is not initialized properly.");
  }

  return { client, db, collection };
}
