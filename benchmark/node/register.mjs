// Registers loader.mjs, so the frontend's TypeScript modules can be imported as they are.
import { register } from "node:module";

register("./loader.mjs", import.meta.url);
