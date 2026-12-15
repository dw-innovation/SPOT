type Listener = () => void;

type EventedMap = {
  on: (event: string, fn: Listener) => unknown;
  off: (event: string, fn: Listener) => unknown;
};

/**
 * Adds the handlers to the map and returns the function that removes them.
 * Leaflet removes a listener only when given the same function, so the
 * cleanup has to hold on to the ones it added.
 */
export const bindMapListeners = (
  map: EventedMap,
  handlers: Record<string, Listener>
): (() => void) => {
  // The map hands its listeners an event object; the handlers take none.
  const bound = Object.entries(handlers).map(
    ([event, handler]) => [event, () => handler()] as const
  );
  bound.forEach(([event, fn]) => map.on(event, fn));
  return () => bound.forEach(([event, fn]) => map.off(event, fn));
};
