import { ButtonHTMLAttributes } from "react";

type Props = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary";
};

const Button = ({ variant = "primary", className = "", ...props }: Props) => (
  <button
    type="button"
    className={`rounded-md px-3 py-1.5 text-sm font-medium disabled:opacity-50 ${
      variant === "primary"
        ? "bg-blue-600 text-white hover:bg-blue-700"
        : "border border-gray-300 bg-white text-gray-700 hover:bg-gray-100"
    } ${className}`}
    {...props}
  />
);

export default Button;
