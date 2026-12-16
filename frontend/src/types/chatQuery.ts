import type { ImageObject, ImageStatus } from "@/lib/imageObjects";
import type { TagCandidates } from "@/lib/interface36";
import { Compass, EdgeOptions, Size, SpotQuery, Top } from "@/types/spotQuery";

// The query format of the SPOT Chat API: entities and properties by name,
// without OSM filters. See lib/chatQuery.server.ts for the conversion.

export type ChatProperty = { name: string; operator?: string; value?: string };

export type ChatEntity = {
  id: number;
  name: string;
  /** Other kinds of object that count as the same entity ("a cafe or a bar"). */
  alternatives?: string[];
  type?: "nwr" | "cluster";
  properties?: ChatProperty[];
  minPoints?: number;
  maxDistance?: string;
  /** Limits on the object's own size ("bigger than 1 ha"). */
  size?: Size;
  /** The n biggest, longest or nearest ("the nearest pharmacy to the station"). */
  top?: Top;
};

export type ChatRelation = EdgeOptions & {
  source: number;
  target: number;
  type: string;
  value?: string;
};

export type ChatQuery = {
  area:
    | { type: "area"; value: string; part?: Compass | "center" }
    | { type: "bbox"; value?: string }
    | { type: "circle" | "along"; value: string; radius: string }
    | { type: "areas"; values: string[] };
  entities: ChatEntity[];
  relations?: ChatRelation[];
};

export type ChatMessage = {
  role: "user" | "assistant";
  content: string;
  /** Set by the chat API on a declined turn; sent back unchanged (the lock). */
  refusal?: string | null;
  signature?: string;
};

export type Helpline = { name: string; phone: string; note?: string };

/** The chat API's `refusal` (API.md, "Declined messages"). */
export type ChatRefusal = {
  category: string;
  locked: boolean;
  url?: string | null;
  helplines?: Helpline[];
  /** self_harm only: the minimal record of a flagged message (never its text). */
  rule?: string | null;
  matched?: string[];
  language?: string | null;
};

/** What /api/transformSentence returns when it uses the chat API. */
export type ChatTurnResponse = {
  reply: string;
  /** The language model that answered (shown in the note above the chat). */
  model?: string;
  query: ChatQuery;
  changed: boolean;
  history: ChatMessage[];
  imr: SpotQuery;
  refusal?: ChatRefusal | null;
  /** A place the message only asked to look at; the map moves there. */
  focus?: string | null;
  /** Names that are not exact descriptors, with the tag search's readings (option buttons). */
  tag_candidates?: TagCandidates[];
  /** SPOT_IMAGE_UPLOAD=on: the objects recognised in an attached photo, as chips; sent back with the next turn. */
  image_objects?: ImageObject[];
  /** A photo turn's outcome (API.md, "Photo search"); null or absent on a normal turn. */
  image_status?: ImageStatus;
};
