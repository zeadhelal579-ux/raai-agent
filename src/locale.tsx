// Provides shared Arabic and English labels and the document direction.
import { createContext, useContext } from "react";
import type { Language } from "./api";

export const LanguageContext = createContext<Language>("en");
export function useText() {
  const language = useContext(LanguageContext);
  return (en: string, ar: string) => language === "ar" ? ar : en;
}

