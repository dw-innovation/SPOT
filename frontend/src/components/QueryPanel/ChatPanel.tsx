import { useMutation, useQueryClient } from "@tanstack/react-query";
import { SendHorizontalIcon } from "lucide-react";
import React, { KeyboardEvent, useEffect, useRef, useState } from "react";

import AiNote from "@/components/AiNote";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { errorLine } from "@/lib/apiErrors";
import { fetchChatTurn, sendFlagReport, validateSpotQuery } from "@/lib/apiServices";
import { clearLastSearch, mergeChatTurn, needsAreaLookup, syncChatQuery } from "@/lib/chat";
import { FLAG_TEXT } from "@/lib/consent";
import { panToPlace } from "@/lib/focus";
import { helpCardFor } from "@/lib/helpCard";
import { IMAGE_PICK_MESSAGE, toggleInSearch } from "@/lib/imageObjects";
import { candidateOptions, pickMessage } from "@/lib/interface36";
import { chatMapView, searchBox } from "@/lib/mapBounds";
import { chatTurnSignal, currentRun, isCurrentRun, isStopped, startNewChat } from "@/lib/searchControl";
import { sendSignal } from "@/lib/signals";
import { trackAction } from "@/lib/utils";
import useChatStore from "@/stores/useChatStore";
import useGlobalStore from "@/stores/useGlobalStore";
import useMapStore from "@/stores/useMapStore";
import useSpotQueryStore from "@/stores/useSpotQueryStore";
import { ChatMessage, ChatRefusal } from "@/types/chatQuery";

import ImageChips from "./ImageChips";
import PhotoAttach, { AttachedPhoto } from "./PhotoAttach";
import SearchFlow from "./SearchFlow";
import SearchStatusBar from "./SearchStatusBar";
import SearchSummary from "./SearchSummary";

// Replies are plain text: a reply is written by a language model a
// user can talk into writing links, images or HTML, so it is never rendered
// as Markdown or HTML and a URL in it is not made clickable. The only links
// shown are the refusal's help link and phone numbers (HelpCard).
const Bubble = ({ message }: { message: ChatMessage }) =>
  message.role === "user" ? (
    <div className="self-end max-w-[85%] rounded-md px-2 py-1 text-sm whitespace-pre-wrap bg-primary text-primary-foreground">
      <span className="sr-only">You: </span>
      {message.content}
    </div>
  ) : (
    <div className="self-start max-w-[85%] rounded-md px-2 py-1 text-sm whitespace-pre-wrap bg-gray-100">
      <span className="sr-only">Assistant: </span>
      {message.content}
    </div>
  );

// A declined message: for self-harm a calm card with
// the helpline directory and tap-to-call numbers, not styled as an error, on
// every reply of the closed chat; for a harmful purpose a notice that the
// chat is closed. The fixed texts are English.
// "Flagged by mistake?": the message was not stored; the user may send this one message
// to the team. Nothing is sent before the second click ("Send this message").
const FlagByMistake = ({ refusal, message }: { refusal: ChatRefusal; message: string }) => {
  const [step, setStep] = useState<"closed" | "asking" | "sending" | "sent" | "failed">("closed");
  if (!message) return null;
  if (step === "sent") return <p className="mt-2 text-xs" role="status">{FLAG_TEXT.sent}</p>;
  if (step === "closed") {
    return (
      <Button type="button" variant="ghost" size="sm" className="mt-1" onClick={() => setStep("asking")}>
        {FLAG_TEXT.ask}
      </Button>
    );
  }
  const send = () => {
    setStep("sending");
    sendFlagReport({ message, refusal }).then(
      () => setStep("sent"),
      () => setStep("failed")
    );
  };
  return (
    <div className="mt-2 text-xs">
      <p>{FLAG_TEXT.explain}</p>
      {step === "failed" && <p role="alert" className="text-red-600">{FLAG_TEXT.failed}</p>}
      <div className="flex gap-2 mt-1">
        <Button type="button" variant="outline" size="sm" disabled={step === "sending"} onClick={send}>
          {FLAG_TEXT.send}
        </Button>
        <Button type="button" variant="ghost" size="sm" disabled={step === "sending"} onClick={() => setStep("closed")}>
          {FLAG_TEXT.cancel}
        </Button>
      </div>
      <p className="italic text-gray-500">{FLAG_TEXT.draft}</p>
    </div>
  );
};

const HelpCardView = ({
  refusal,
  onReset,
  lastMessage,
}: {
  refusal: ChatRefusal | null;
  onReset: () => void;
  lastMessage: string;
}) => {
  const card = helpCardFor(refusal);
  if (card.kind === "none") return null;
  if (card.kind === "support") {
    return (
      <section
        aria-label="Help is available"
        lang="en"
        className="self-stretch p-3 text-sm border rounded-md border-sky-300 bg-sky-50"
      >
        <p className="font-semibold">You do not have to face this alone.</p>
        {card.helplines.length > 0 && (
          <ul className="mt-2 flex flex-col gap-1">
            {card.helplines.map((line) => (
              <li key={`${line.name}-${line.phone}`}>
                {line.name}:{" "}
                {line.href ? (
                  <a href={line.href} className="font-semibold underline">
                    {line.phone}
                  </a>
                ) : (
                  <span className="font-semibold">{line.phone}</span>
                )}
                {line.note ? ` (${line.note})` : ""}
              </li>
            ))}
          </ul>
        )}
        {card.url && (
          <p className="mt-2">
            <a href={card.url} target="_blank" rel="noopener noreferrer" className="font-semibold underline">
              Find a helpline in your country
            </a>
          </p>
        )}
        <Button type="button" variant="ghost" size="sm" className="mt-2" onClick={onReset}>
          Start a new chat
        </Button>
        {refusal && <FlagByMistake key={lastMessage} refusal={refusal} message={lastMessage} />}
      </section>
    );
  }
  return (
    <section
      aria-label="This chat is closed"
      lang="en"
      className="self-stretch p-3 text-sm border rounded-md border-gray-300 bg-gray-50"
    >
      <p>This chat is closed. You can start a new search at any time.</p>
      <Button type="button" variant="outline" size="sm" className="mt-2" onClick={onReset}>
        Start a new chat
      </Button>
    </section>
  );
};

// Refines the current search in a conversation with the SPOT Chat API. The
// first message comes from the input stepper; every later one edits the
// query, and the map is updated through the stepper's last steps.
// A photo with no typed follow-up: the chat still needs some text (see PromptInput's own copy).
const PHOTO_ONLY_MESSAGE = "I'm attaching a photo.";

const ChatPanel = () => {
  const history = useChatStore((state) => state.history);
  const chatQuery = useChatStore((state) => state.chatQuery);
  const refusal = useChatStore((state) => state.refusal);
  const locked = refusal?.locked === true;
  const setChat = useChatStore((state) => state.setChat);
  const setSpotQuery = useSpotQueryStore((state) => state.setSpotQuery);
  const goToStep = useGlobalStore((state) => state.goToStep);
  const setSearchActive = useGlobalStore((state) => state.setSearchActive);
  const imageUploadEnabled = useChatStore((state) => state.imageUploadEnabled);
  const imageObjects = useChatStore((state) => state.imageObjects);

  // The message the card is about: the user's last one (kept in the history, never stored by SPOT).
  const lastUserMessage = [...history].reverse().find((m) => m.role === "user")?.content ?? "";

  const [inputValue, setInputValue] = useState("");
  const [photo, setPhoto] = useState<AttachedPhoto | null>(null);
  const [error, setError] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const [confirmingNewChat, setConfirmingNewChat] = useState(false);

  const { mutate, isPending, variables } = useMutation({
    // Each turn belongs to the run it started in: once the user stops it or starts a new chat, its answer is
    // dropped instead of writing the old conversation back (searchControl).
    onMutate: () => currentRun(),
    mutationFn: (turn: Parameters<typeof fetchChatTurn>[0]) => fetchChatTurn({ ...turn, signal: chatTurnSignal() }),
    onSuccess: async (data, sent, started) => {
      if (!isCurrentRun(started)) return;
      setError(null);
      // "show me Paris" only moves the map.
      if (data.focus && !data.refusal) void panToPlace(data.focus);
      // Close tag candidates become buttons under the reply.
      useChatStore.getState().setCandidates(data.refusal ? [] : candidateOptions(data.tag_candidates));
      // Nothing to run: only the reply and chat state are kept; the map search stays.
      if (data.refusal || !data.changed || !sent.query) {
        setChat(data.history, data.query, data.refusal, data.model, data.image_objects, data.image_status);
        return;
      }

      const current = useSpotQueryStore.getState().spotQuery;
      const { spotQuery, areaChanged } = mergeChatTurn({
        current,
        sent: sent.query,
        received: data.query,
        imr: data.imr,
      });
      if (spotQuery.area.type === "bbox" && areaChanged) {
        const { bounds } = useMapStore.getState();
        spotQuery.area = {
          type: "bbox",
          bbox: searchBox(bounds),
        };
      }

      try {
        await validateSpotQuery(spotQuery, sent.message);
      } catch (e) {
        if (isCurrentRun(started)) setError(`The new query could not be validated. Try rephrasing. (${errorLine(e)})`);
        return;
      }
      if (!isCurrentRun(started)) return;

      // The state before this change, for "Undo".
      useChatStore.getState().setPrevious({ history, chatQuery: sent.query, spotQuery: current });
      // The changed search replaces the old one at once: its "no results" line, its dots and the marker of a
      // place shown before go, and the summary shows the new query (setChat clears the line).
      clearLastSearch();
      setChat(data.history, data.query, null, data.model, data.image_objects, data.image_status);
      setSpotQuery(spotQuery);
      // A new area has to be picked again; otherwise just rerun the query.
      goToStep(
        areaChanged && needsAreaLookup(spotQuery.area)
          ? "areaSelector"
          : "mapQuery"
      );
      setSearchActive(true);
    },
    onError: (e, sent, started) => {
      // Stopped with the X: the message goes back into the box, to be changed and sent again.
      if (isStopped(e)) {
        setInputValue((value) => value || sent.message);
        return;
      }
      if (started !== undefined && isCurrentRun(started)) setError(errorLine(e));
    },
  });

  useEffect(() => {
    listRef.current?.scrollTo({ top: listRef.current.scrollHeight });
  }, [history, isPending]);

  // The conversation stays at its newest line when the list itself changes size: the area card or the
  // result line appearing below it shrinks the list after the scroll above, which hid the photo's chips
  // (and the tag candidates) under the card. Only while the reader is at the bottom; scrolled up, it stays.
  useEffect(() => {
    const list = listRef.current;
    if (!list || typeof ResizeObserver === "undefined") return;
    let atBottom = true;
    const onScroll = () => {
      atBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 8;
    };
    const observer = new ResizeObserver(() => {
      if (atBottom) list.scrollTo({ top: list.scrollHeight });
    });
    observer.observe(list);
    if (list.firstElementChild) observer.observe(list.firstElementChild);
    list.addEventListener("scroll", onScroll);
    return () => {
      observer.disconnect();
      list.removeEventListener("scroll", onScroll);
    };
  }, []);

  const send = (text?: string, objects?: typeof imageObjects) => {
    const typed = (text ?? inputValue).trim();
    const message = typed || (photo ? PHOTO_ONLY_MESSAGE : "");
    if (!message || isPending || !chatQuery || locked) return;
    // Never the message itself: Matomo gets no free text.
    trackAction("chat", "message");
    const { spotQuery } = useSpotQueryStore.getState();
    // What the last search found goes along while the search is still the one it ran for.
    const { searchResult } = useChatStore.getState();
    const { bounds } = useMapStore.getState();
    mutate({
      message,
      query: syncChatQuery(chatQuery, spotQuery),
      history,
      ...(searchResult && searchResult.forQuery === JSON.stringify(spotQuery)
        ? { searchResult: searchResult.result }
        : {}),
      ...(photo ? { image: photo.image, mapView: chatMapView(bounds) } : {}),
      ...((objects ?? imageObjects).length ? { imageObjects: objects ?? imageObjects } : {}),
    });
    if (text === undefined) setInputValue("");
    setPhoto(null);
  };

  // A tapped chip: toggle it and send a turn with the new picks (API.md, "Photo search" — the chat
  // API rebuilds the search when `image_objects`' `in_search` differs from the current query).
  const toggleChip = (name: string) => send(IMAGE_PICK_MESSAGE, toggleInSearch(imageObjects, name));

  const queryClient = useQueryClient();
  const candidates = useChatStore((state) => state.candidates);
  const previous = useChatStore((state) => state.previous);

  // Undo the last change of the chat; counted as a signal (no text).
  const undo = () => {
    if (!previous || isPending) return;
    sendSignal("undo");
    setChat(previous.history, previous.chatQuery, null);
    useChatStore.getState().setPrevious(null);
    useChatStore.getState().setCandidates([]);
    // The search of that state was run before: its cached answer would end the step without a change, so
    // it is asked again.
    queryClient.removeQueries({ queryKey: ["osmData", JSON.stringify(previous.spotQuery)] });
    setSpotQuery(previous.spotQuery);
    goToStep("mapQuery");
    setSearchActive(true);
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  };

  // "New search" forgets everything: the conversation, the query the next message would be sent with, the
  // results on the map and any request still running (the user's demo test, 30 Nov 2026).
  const startOver = () => {
    setConfirmingNewChat(false);
    startNewChat(queryClient);
  };

  return (
    <div className="flex flex-col flex-1 min-h-0 gap-2">
      <div className="flex items-center justify-between shrink-0">
        <h3 className="text-lg font-semibold">Your search</h3>
        <div className="flex gap-1">
          {previous && (
            <Button variant="ghost" size="sm" onClick={undo} disabled={isPending}>
              Undo
            </Button>
          )}
          <Button variant="ghost" size="sm" onClick={() => setConfirmingNewChat(true)}>
            New search
          </Button>
        </div>
      </div>
      <Dialog open={confirmingNewChat} onOpenChange={setConfirmingNewChat}>
        <DialogContent className="sm:max-w-[425px] z-[20000]">
          <DialogHeader>
            <DialogTitle>Start a new search?</DialogTitle>
            <DialogDescription>
              This discards the current conversation, the search and its results on the map.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter className="gap-2">
            <Button type="button" variant="outline" onClick={() => setConfirmingNewChat(false)}>
              Keep this search
            </Button>
            <Button type="button" onClick={startOver}>
              Discard and start new
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <div className="shrink-0">
        <SearchSummary />
      </div>
      {/* min-h-full with justify-end keeps a short conversation sitting just
          above the composer, the way a chat reads, while a long one still
          scrolls from the top instead of being clipped. */}
      {/* A log region: a screen reader reads each new reply out. */}
      <div
        ref={listRef}
        className="flex-1 min-h-0 -mx-1 overflow-y-auto px-1"
        role="log"
        aria-live="polite"
        aria-relevant="additions"
        aria-label="Conversation"
        tabIndex={0}
      >
        <div className="flex flex-col justify-end gap-2 min-h-full">
        {history.map((message, i) => (
          <Bubble key={i} message={message} />
        ))}
        {isPending && variables && (
          <Bubble message={{ role: "user", content: variables.message }} />
        )}
        {!isPending && candidates.length > 0 && !locked && (
          <div className="flex flex-col gap-1 self-start" data-testid="candidate-options">
            {candidates.map((item) => (
              <div key={item.entity} className="flex flex-wrap items-center gap-1 text-xs">
                <span>{item.name}?</span>
                {item.options.map((option) => (
                  <Button
                    key={option}
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => send(pickMessage(item.name, option))}
                  >
                    {option}
                  </Button>
                ))}
              </div>
            ))}
          </div>
        )}
        {!isPending && imageObjects.length > 0 && !locked && (
          <ImageChips objects={imageObjects} disabled={isPending} onToggle={toggleChip} />
        )}
        {!isPending && <HelpCardView refusal={refusal} onReset={startOver} lastMessage={lastUserMessage} />}
        </div>
      </div>
      {error && (
        <p role="alert" className="text-sm text-red-600 shrink-0">
          {error}
        </p>
      )}
      <div className="flex flex-col gap-2 shrink-0 empty:hidden">
        <SearchFlow />
        <SearchStatusBar />
      </div>
      <div className="flex flex-col gap-1 pt-3 border-t shrink-0">
      <PhotoAttach
        imageUploadEnabled={imageUploadEnabled}
        disabled={isPending || locked}
        photo={photo}
        onPhoto={setPhoto}
        onClear={() => setPhoto(null)}
      />
      <form className="flex items-end gap-2">
        <Textarea
          placeholder={locked ? "This chat is closed" : "Refine your search, e.g. “make it 200 m”"}
          onChange={({ target: { value } }) => setInputValue(value)}
          value={inputValue}
          onKeyDown={handleKeyDown}
          disabled={isPending || locked}
          maxLength={2000}
          aria-label="Refine your search"
        />
        <Button
          type="button"
          size="icon"
          className="w-10 h-10 transition-transform rounded-full shadow-md shrink-0 hover:scale-105 active:scale-95 disabled:shadow-none"
          onClick={() => send()}
          disabled={isPending || locked || (!inputValue.trim() && !photo)}
          aria-label="Send"
        >
          <SendHorizontalIcon className="w-5 h-5" />
        </Button>
      </form>
      <AiNote />
      </div>
    </div>
  );
};

export default ChatPanel;
