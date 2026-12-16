import { PaperclipIcon, XIcon } from "lucide-react";
import React, { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { ACCEPTED_IMAGE_TYPES, downscaleForUpload, PhotoTooLargeError } from "@/lib/photoUpload";
import { cn } from "@/lib/utils";

export type AttachedPhoto = { image: string; previewUrl: string };

/**
 * The attach button, drag-and-drop target and thumbnail for photo search:
 * one photo, downscaled in the browser (lib/photoUpload.ts) before it ever reaches the server, with
 * a small preview of the picked file (never sent: the preview is a local object URL, the upload is
 * the downscaled base64). Shown only when the chat server has photo search on (`imageUpload`).
 */
const PhotoAttach = ({
  imageUploadEnabled,
  disabled,
  photo,
  onPhoto,
  onClear,
  className,
}: {
  imageUploadEnabled: boolean;
  disabled?: boolean;
  photo: AttachedPhoto | null;
  onPhoto: (photo: AttachedPhoto) => void;
  onClear: () => void;
  className?: string;
}) => {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragOver, setDragOver] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const previewUrl = photo?.previewUrl;

  // The preview's object URL holds the picked file in memory until it is revoked: free it once the
  // photo is replaced, sent or removed, and when the input goes away.
  useEffect(() => {
    if (!previewUrl) return;
    return () => URL.revokeObjectURL(previewUrl);
  }, [previewUrl]);

  const take = async (file: File | undefined | null) => {
    if (!file) return;
    setError(null);
    try {
      const image = await downscaleForUpload(file);
      onPhoto({ image, previewUrl: URL.createObjectURL(file) });
    } catch (e) {
      setError(e instanceof PhotoTooLargeError ? "That photo is too large." : "The photo could not be read.");
    }
  };

  if (!imageUploadEnabled) return null;

  return (
    <div
      className={cn("flex flex-col gap-1", className)}
      onDragOver={(e) => {
        e.preventDefault();
        setDragOver(true);
      }}
      onDragLeave={() => setDragOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragOver(false);
        void take(e.dataTransfer.files[0]);
      }}
    >
      {photo ? (
        <div className="flex items-center gap-2 p-1 border rounded-md border-gray-200 bg-gray-50">
          {/* eslint-disable-next-line @next/next/no-img-element -- a local object URL preview, never uploaded */}
          <img src={photo.previewUrl} alt="Attached photo" className="object-cover w-10 h-10 rounded" />
          <span className="flex-1 text-xs text-gray-500">Photo attached</span>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="w-6 h-6"
            onClick={onClear}
            aria-label="Remove the attached photo"
          >
            <XIcon className="w-4 h-4" />
          </Button>
        </div>
      ) : (
        <div
          className={cn(
            "flex items-center gap-2 rounded-md border border-dashed px-2 py-1 text-xs text-gray-500",
            dragOver ? "border-primary bg-primary/5" : "border-gray-200"
          )}
        >
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="w-7 h-7 shrink-0"
            disabled={disabled}
            onClick={() => inputRef.current?.click()}
            aria-label="Attach a photo"
          >
            <PaperclipIcon className="w-4 h-4" />
          </Button>
          <span>Attach a photo, or drag one here</span>
        </div>
      )}
      <input
        ref={inputRef}
        type="file"
        accept={ACCEPTED_IMAGE_TYPES.join(",")}
        className="hidden"
        onChange={(e) => {
          void take(e.target.files?.[0]);
          e.target.value = "";
        }}
      />
      {error && (
        <p role="alert" className="text-xs text-red-600">
          {error}
        </p>
      )}
    </div>
  );
};

export default PhotoAttach;
