import { MongoClient, Db, Collection } from "mongodb";

const MONGO_URI: string = process.env.MONGO_URI || "";
const MONGO_DB_NAME: string = process.env.MONGO_DB_NAME || "";

let client: MongoClient | null = null;
let db: Db | null = null;

export async function connectToDatabase(col: string): Promise<{
  client: MongoClient;
  db: Db;
  collection: Collection;
}> {
  if (!client) {
    client = await MongoClient.connect(MONGO_URI);
    console.log("Connected to MongoDB");
    db = client.db(MONGO_DB_NAME);
  }

  if (!db) {
    throw new Error("MongoDB database is not initialized.");
  }

  const collection = db.collection(col);
  return { client, db, collection };
}
