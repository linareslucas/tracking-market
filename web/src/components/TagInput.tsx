import { KeyboardEvent, useEffect, useState } from "react";

export interface Option { value: string; label: string }

/** Free tags (keywords) or tags picked from suggestions (CPV, zones). */
export default function TagInput({
  values,
  onChange,
  placeholder,
  suggest,
  labelFor,
  freeText = true,
}: {
  values: string[];
  onChange: (values: string[]) => void;
  placeholder?: string;
  suggest?: (query: string) => Promise<Option[]> | Option[];
  labelFor?: (value: string) => string;
  freeText?: boolean;
}) {
  const [text, setText] = useState("");
  const [options, setOptions] = useState<Option[]>([]);

  useEffect(() => {
    if (!suggest || !text.trim()) {
      setOptions([]);
      return;
    }
    let cancelled = false;
    const t = setTimeout(async () => {
      const res = await suggest(text.trim());
      if (!cancelled) setOptions(res.filter((o) => !values.includes(o.value)).slice(0, 20));
    }, 150);
    return () => {
      cancelled = true;
      clearTimeout(t);
    };
  }, [text, suggest, values]);

  const add = (v: string) => {
    const value = v.trim();
    if (value && !values.includes(value)) onChange([...values, value]);
    setText("");
    setOptions([]);
  };
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter" || (freeText && e.key === ",")) {
      e.preventDefault();
      if (options.length && !freeText) add(options[0].value);
      else if (freeText) add(text);
    } else if (e.key === "Backspace" && !text && values.length) {
      onChange(values.slice(0, -1));
    }
  };

  return (
    <div>
      <div className="tags">
        {values.map((v) => (
          <span key={v}>
            {labelFor ? labelFor(v) : v}
            <button type="button" aria-label={`Retirer ${v}`} onClick={() => onChange(values.filter((x) => x !== v))}>×</button>
          </span>
        ))}
        <input value={text} placeholder={placeholder} onChange={(e) => setText(e.target.value)} onKeyDown={onKey} />
      </div>
      {options.length > 0 && (
        <div className="suggest">
          {options.map((o) => (
            <div key={o.value} onMouseDown={(e) => { e.preventDefault(); add(o.value); }}>{o.label}</div>
          ))}
        </div>
      )}
    </div>
  );
}
