import { z } from "zod";

export const validateDateRangeTimeUnit = (input: {
  startDate?: string;
  endDate?: string;
  timeUnit: "day" | "month";
}) => {
  const schema = z.object({
    startDate: z
      .string()
      .refine((dateString) => !isNaN(Date.parse(dateString)), {
        message: "Invalid date format",
      })
      .optional(),
    endDate: z
      .string()
      .refine((dateString) => !isNaN(Date.parse(dateString)), {
        message: "Invalid date format",
      })
      .optional(),
    timeUnit: z.enum(["day", "month"]),
  });

  const parsedInput = schema.safeParse(input);
  if (!parsedInput.success) {
    throw new Error("Invalid input");
  }

  return parsedInput;
};

export const validateDateRange = (input: {
  startDate?: string;
  endDate?: string;
}) => {
  const schema = z.object({
    startDate: z
      .string()
      .refine((dateString) => !isNaN(Date.parse(dateString)), {
        message: "Invalid date format",
      })
      .optional(),
    endDate: z
      .string()
      .refine((dateString) => !isNaN(Date.parse(dateString)), {
        message: "Invalid date format",
      })
      .optional(),
  });

  const parsedInput = schema.safeParse(input);
  if (!parsedInput.success) {
    throw new Error("Invalid input");
  }

  return parsedInput;
};
