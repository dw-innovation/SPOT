import { ReactNode } from "react";

type Props = {
  title: string;
  // Rendered right-aligned in the header (toggles, counts, buttons).
  actions?: ReactNode;
  className?: string;
  // The anchor of a link to this card (the status page links to #errors).
  id?: string;
  children: ReactNode;
};

const Card = ({ title, actions, className = "", id, children }: Props) => (
  <section
    id={id}
    className={`flex flex-col gap-4 rounded-lg border border-gray-200 bg-white p-4 shadow-sm ${className}`}
  >
    <header className="flex flex-wrap items-center gap-2">
      <h2 className="text-lg font-semibold">{title}</h2>
      {actions && <div className="ml-auto flex items-center gap-2">{actions}</div>}
    </header>
    {children}
  </section>
);

export default Card;
