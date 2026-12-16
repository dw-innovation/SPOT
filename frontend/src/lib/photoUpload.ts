// The browser's half of the photo search: downscale the
// picked file to a JPEG of at most LONG_SIDE on its long side before it goes anywhere, so the
// base64 that reaches /api/transformSentence stays well under the chat API's 8 MB cap and the
// photo never leaves the device at full size. The chat server strips EXIF/GPS itself (the image
// lab's `prepare`); this step only shrinks the picture, it does not need to touch metadata.

export const LONG_SIDE = 1024;
export const JPEG_QUALITY = 0.85;

/** Picture types a phone or a browser's file picker commonly gives for a photo. */
export const ACCEPTED_IMAGE_TYPES = ["image/jpeg", "image/png", "image/webp", "image/heic", "image/heif"];

export class PhotoTooLargeError extends Error {}

/** A rough cap on the original file before it is even decoded: a phone photo is a few MB, not more. */
export const MAX_SOURCE_BYTES = 25 * 1024 * 1024;

/** The downscaled size for a picture of `width` x `height`, at most `longSide` on the long edge. */
export const sized = (width: number, height: number, longSide: number): [number, number] => {
  const long = Math.max(width, height);
  if (long <= longSide) return [width, height];
  const scale = longSide / long;
  return [Math.round(width * scale), Math.round(height * scale)];
};

/**
 * Reads a picked file, downscales it to at most `longSide` on its long edge and re-encodes it as
 * JPEG, returning the base64 text `/api/transformSentence` takes as `image` (no data: prefix).
 * Decoding happens through the browser's own `createImageBitmap`/canvas, never a worker that
 * writes the photo anywhere; nothing here persists the file or its pixels beyond the call.
 */
export const downscaleForUpload = async (
  file: File,
  longSide: number = LONG_SIDE
): Promise<string> => {
  if (file.size > MAX_SOURCE_BYTES) {
    throw new PhotoTooLargeError(`the photo is larger than ${MAX_SOURCE_BYTES} bytes`);
  }
  const bitmap = await createImageBitmap(file);
  const [width, height] = sized(bitmap.width, bitmap.height, longSide);
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("no 2d canvas context");
  ctx.drawImage(bitmap, 0, 0, width, height);
  bitmap.close?.();
  const blob: Blob = await new Promise((resolve, reject) =>
    canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("could not encode the photo"))), "image/jpeg", JPEG_QUALITY)
  );
  const buffer = await blob.arrayBuffer();
  let binary = "";
  const bytes = new Uint8Array(buffer);
  // btoa wants a binary string; chunked to stay well under the engines' argument-count limits.
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
};
