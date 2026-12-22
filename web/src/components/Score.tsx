import { scoreClass } from "../format";

export default function Score({ value, large = false }: { value: number | null; large?: boolean }) {
  return (
    <span className={`${scoreClass(value)} ${large ? "score-large" : ""}`}
          title={value === null ? "Pas encore noté par l'IA" : `Note de l'IA : ${value} %`}>
      {value === null ? "–" : <span>{value}<small>%</small></span>}
    </span>
  );
}
