// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type ResultOf<T extends (...args: any[]) => Promise<any>> = Awaited<
  ReturnType<T>
>;

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type SingleResultOf<T extends (...args: any[]) => Promise<any>> =
  Awaited<ReturnType<T>> extends (infer Item)[] ? Item : never;
