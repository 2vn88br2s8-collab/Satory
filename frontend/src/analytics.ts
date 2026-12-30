type Observation = {
  period: string;
  region: string;
  category: string;
  source: string;
  confidence: number;
  value: number;
};

type Formula = {
  id: string;
  name: string;
  family: "standard" | "specific";
  description: string;
  equation: string;
  fields?: Array<{ id: string; label: string; unit: string }>;
  calculate: (values: number[], inputs: Record<string, number>) => number | null;
};

const formulas: Formula[] = [
  { id: "moving-average", name: "Скользящее среднее", family: "standard", description: "Среднее последних N наблюдений после сортировки по периоду.", equation: "MAₙ = (xₜ + … + xₜ₋ₙ₊₁) / n", fields: [{id:"window",label:"Окно (число наблюдений)",unit:"N"}], calculate: (v,i) => { const n=Math.floor(i.window); return n>0&&v.length>=n?v.slice(-n).reduce((a,b)=>a+b,0)/n:null; } },
  { id: "zscore", name: "Z-оценка", family: "standard", description: "Число стандартных отклонений выбранного значения от среднего выборки.", equation: "z = (x − μ) / σ", fields: [{id:"x",label:"Проверяемое значение",unit:"x"}], calculate: (v,i) => { if(!v.length)return null;const m=v.reduce((a,b)=>a+b,0)/v.length;const s=Math.sqrt(v.reduce((a,b)=>a+(b-m)**2,0)/v.length);return s>0?(i.x-m)/s:null; } },
  { id: "count", name: "Количество наблюдений", family: "standard", description: "Число записей после применения фильтров.", equation: "N", calculate: v => v.length },
  { id: "sum", name: "Сумма", family: "standard", description: "Сумма числовых значений выборки.", equation: "Σ xᵢ", calculate: v => v.reduce((a, b) => a + b, 0) },
  { id: "mean", name: "Среднее арифметическое", family: "standard", description: "Средний уровень показателя.", equation: "Σ xᵢ / N", calculate: v => v.length ? v.reduce((a, b) => a + b, 0) / v.length : null },
  { id: "median", name: "Медиана", family: "standard", description: "Центральное значение упорядоченной выборки.", equation: "median(x)", calculate: v => { if (!v.length) return null; const s = [...v].sort((a,b)=>a-b); const m=Math.floor(s.length/2); return s.length%2?s[m]:(s[m-1]+s[m])/2; } },
  { id: "min", name: "Минимум", family: "standard", description: "Наименьшее значение.", equation: "min(xᵢ)", calculate: v => v.length ? Math.min(...v) : null },
  { id: "max", name: "Максимум", family: "standard", description: "Наибольшее значение.", equation: "max(xᵢ)", calculate: v => v.length ? Math.max(...v) : null },
  { id: "stddev", name: "Стандартное отклонение", family: "standard", description: "Разброс значений относительно среднего (генеральная совокупность).", equation: "√(Σ(xᵢ−μ)² / N)", calculate: v => v.length ? Math.sqrt(v.reduce((a,b)=>a+(b-v.reduce((x,y)=>x+y,0)/v.length)**2,0)/v.length) : null },
  { id: "cv", name: "Коэффициент вариации", family: "standard", description: "Относительный разброс в процентах; среднее должно быть ненулевым.", equation: "σ / |μ| × 100%", calculate: v => { if (!v.length) return null; const mean=v.reduce((a,b)=>a+b,0)/v.length; if (!mean) return null; const sd=Math.sqrt(v.reduce((a,b)=>a+(b-mean)**2,0)/v.length); return sd/Math.abs(mean)*100; } },
  { id: "growth", name: "Темп изменения", family: "standard", description: "Изменение первого значения к последнему в порядке периода.", equation: "(xₜ / x₀ − 1) × 100%", calculate: v => v.length<2||v[0]===0?null:(v[v.length-1]/v[0]-1)*100 },
  { id: "cagr", name: "Среднегодовой темп роста", family: "standard", description: "Геометрический среднегодовой рост для положительных начального и конечного значений.", equation: "((xₜ / x₀)^(1/n) − 1) × 100%", calculate: (v,i) => v.length<2||v[0]<=0||v[v.length-1]<=0||!i.periods?null:(Math.pow(v[v.length-1]/v[0],1/i.periods)-1)*100 },
  { id: "debt-gdp", name: "Государственный долг к ВВП", family: "specific", description: "Отношение валового государственного долга к номинальному ВВП.", equation: "Госдолг / ВВП × 100%", fields: [{id:"debt",label:"Государственный долг",unit:"ден. ед."},{id:"gdp",label:"Номинальный ВВП",unit:"ден. ед."}], calculate: (_,i)=>i.gdp>0?i.debt/i.gdp*100:null },
  { id: "fiscal", name: "Бюджетный баланс к ВВП", family: "specific", description: "Профицит или дефицит бюджета относительно ВВП.", equation: "(Доходы − Расходы) / ВВП × 100%", fields: [{id:"revenue",label:"Доходы бюджета",unit:"ден. ед."},{id:"spending",label:"Расходы бюджета",unit:"ден. ед."},{id:"gdp",label:"ВВП",unit:"ден. ед."}], calculate: (_,i)=>i.gdp>0?(i.revenue-i.spending)/i.gdp*100:null },
  { id: "mortality", name: "Общий коэффициент смертности", family: "specific", description: "Число смертей за период на тысячу человек среднегодового населения.", equation: "Смерти / Население × 1000", fields: [{id:"deaths",label:"Число смертей",unit:"чел."},{id:"population",label:"Среднегодовое население",unit:"чел."}], calculate: (_,i)=>i.population>0?i.deaths/i.population*1000:null },
  { id: "density", name: "Плотность населения", family: "specific", description: "Численность населения на квадратный километр.", equation: "Население / Площадь", fields: [{id:"population",label:"Население",unit:"чел."},{id:"area",label:"Площадь",unit:"км²"}], calculate: (_,i)=>i.area>0?i.population/i.area:null },
  { id: "gdp-pc", name: "ВВП на душу населения", family: "specific", description: "Средний объём ВВП в расчёте на одного жителя.", equation: "ВВП / Население", fields: [{id:"gdp",label:"ВВП",unit:"ден. ед."},{id:"population",label:"Население",unit:"чел."}], calculate: (_,i)=>i.population>0?i.gdp/i.population:null },
  { id: "inflation", name: "Инфляция по ИПЦ", family: "specific", description: "Изменение индекса потребительских цен между двумя периодами.", equation: "((ИПЦₜ / ИПЦₜ₋₁) − 1) × 100%", fields: [{id:"current",label:"Текущий ИПЦ",unit:"индекс"},{id:"previous",label:"Предыдущий ИПЦ",unit:"индекс"}], calculate: (_,i)=>i.previous>0?(i.current/i.previous-1)*100:null },
  { id: "trade", name: "Торговый баланс", family: "specific", description: "Разница между экспортом и импортом товаров и услуг.", equation: "Экспорт − Импорт", fields: [{id:"exports",label:"Экспорт",unit:"ден. ед."},{id:"imports",label:"Импорт",unit:"ден. ед."}], calculate: (_,i)=>i.exports-i.imports },
  { id: "energy", name: "Зависимость от импорта энергии", family: "specific", description: "Доля чистого импорта в общем потреблении энергии. Отрицательные значения возможны при чистом экспорте.", equation: "Чистый импорт / Потребление × 100%", fields: [{id:"imports",label:"Чистый импорт",unit:"энерг. ед."},{id:"consumption",label:"Потребление",unit:"энерг. ед."}], calculate: (_,i)=>i.consumption>0?i.imports/i.consumption*100:null },
  { id: "hhi", name: "Индекс концентрации HHI", family: "specific", description: "Сумма квадратов долей участников рынка; доли вводятся в процентах через точку с запятой.", equation: "Σ sᵢ²", fields: [{id:"shares",label:"Доли рынка",unit:"%; через ;"}], calculate: (_,i)=>{const raw=String(i.shares);void raw;return null;} },
  { id: "unemployment", name: "Уровень безработицы", family: "specific", description: "Доля безработных в рабочей силе.", equation: "Безработные / Рабочая сила × 100%", fields: [{id:"unemployed",label:"Безработные",unit:"чел."},{id:"labor",label:"Рабочая сила",unit:"чел."}], calculate: (_,i)=>i.labor>0?i.unemployed/i.labor*100:null },
];

function parseObservations(raw: string): Observation[] {
  return raw.split(/\r?\n/).map(line=>line.trim()).filter(Boolean).filter((line,index)=>index>0)
    .map(line=>line.split(";").map(cell=>cell.trim()))
    .filter(cells=>cells.length>=6)
    .map(cells=>({period:cells[0],region:cells[1],category:cells[2],source:cells[3],confidence:Number(cells[4]),value:Number(cells[5])}))
    .filter(row=>row.period&&row.region&&row.category&&row.source&&Number.isFinite(row.confidence)&&row.confidence>=0&&row.confidence<=1&&Number.isFinite(row.value));
}

export function mountAnalyticsPanel(): void {
  const header=document.querySelector<HTMLElement>(".topbar");
  const globe=document.querySelector<HTMLElement>(".globe-panel");
  if(!header||!globe)return;
  const trigger=document.createElement("button");
  trigger.type="button";trigger.className="analytics-trigger";trigger.textContent="Аналитика";
  trigger.setAttribute("aria-expanded","false");trigger.setAttribute("aria-controls","analytics-panel");
  const auth=header.querySelector("#sign-in");
  if(auth)header.insertBefore(trigger,auth);else header.append(trigger);

  const panel=document.createElement("aside");
  panel.id="analytics-panel";panel.className="analytics-panel";panel.hidden=true;
  panel.setAttribute("aria-label","Аналитическая рабочая панель");
  panel.innerHTML=`
    <div class="analytics-head"><div><span class="analytics-kicker">RESEARCH WORKSPACE</span><h2>Аналитика</h2></div><button type="button" class="analytics-close" aria-label="Закрыть аналитику">×</button></div>
    <p class="analytics-note">Загрузите собственную выборку или используйте значения в калькуляторе. Фильтры применяются к загруженным наблюдениям.</p>
    <details class="analytics-data"><summary>Данные и фильтры</summary>
      <label class="analytics-field">Наблюдения (CSV с разделителем ;)<textarea class="analytics-csv" rows="5" spellcheck="false">period;region;category;source;confidence;value
2024;Украина;Экономика;World Bank;0.95;100
2025;Украина;Экономика;World Bank;0.95;108
2026;Украина;Экономика;World Bank;0.95;114</textarea></label>
      <div class="analytics-grid">
        <label class="analytics-field">Категория<select data-filter="category"><option value="">Все</option></select></label>
        <label class="analytics-field">Регион<select data-filter="region"><option value="">Все</option></select></label>
        <label class="analytics-field">Источник<select data-filter="source"><option value="">Все</option></select></label>
        <label class="analytics-field">Уверенность от<input data-filter="confidence" type="number" min="0" max="1" step="0.05" value="0"></label>
        <label class="analytics-field">Период с<input data-filter="from" placeholder="2020"></label>
        <label class="analytics-field">Период по<input data-filter="to" placeholder="2026"></label>
      </div><p class="analytics-help">Строка: период;регион;категория;источник;уверенность 0–1;значение. Первая строка — заголовок.</p>
    </details>
    <label class="analytics-field">Тип формулы<select class="analytics-family"><option value="standard">Стандартные</option><option value="specific">Специфические</option></select></label>
    <label class="analytics-field">Метод расчёта<select class="analytics-formula"></select></label>
    <p class="analytics-equation" aria-live="polite"></p>
    <div class="analytics-inputs"></div>
    <div class="analytics-result" role="status" aria-live="polite"><span>Результат</span><strong>—</strong><small>Расчёт появится после ввода данных.</small></div>
    <button type="button" class="analytics-calculate">Рассчитать</button>
    <p class="analytics-caveat">Результат зависит от полноты, единиц измерения и сопоставимости источников. Корреляция не доказывает причинность.</p>`;
  globe.append(panel);
  const close=():void=>{panel.hidden=true;trigger.setAttribute("aria-expanded","false");};
  trigger.addEventListener("click",()=>{const open=panel.hidden;panel.hidden=!open;trigger.setAttribute("aria-expanded",String(open));});
  panel.querySelector(".analytics-close")?.addEventListener("click",close);
  document.addEventListener("keydown",event=>{if(event.key==="Escape"&&!panel.hidden)close();});

  const csv=panel.querySelector<HTMLTextAreaElement>(".analytics-csv")!;
  const family=panel.querySelector<HTMLSelectElement>(".analytics-family")!;
  const selector=panel.querySelector<HTMLSelectElement>(".analytics-formula")!;
  const equation=panel.querySelector<HTMLElement>(".analytics-equation")!;
  const inputs=panel.querySelector<HTMLElement>(".analytics-inputs")!;
  const result=panel.querySelector<HTMLElement>(".analytics-result")!;
  const filters=Array.from(panel.querySelectorAll<HTMLInputElement|HTMLSelectElement>("[data-filter]"));
  const calculateButton=panel.querySelector<HTMLButtonElement>(".analytics-calculate")!;
  const selectedFormula=():Formula=>formulas.find(f=>f.id===selector.value)!;
  const refreshFilters=():void=>{
    const rows=parseObservations(csv.value);
    for(const key of ["category","region","source"]){
      const select=panel.querySelector<HTMLSelectElement>(`[data-filter="${key}"]`)!;
      const previous=select.value;
      const options=[...new Set(rows.map(row=>row[key as "category"|"region"|"source"]))].sort();
      select.replaceChildren(new Option("Все",""),...options.map(value=>new Option(value,value)));
      select.value=options.includes(previous)?previous:"";
    }
  };
  const refreshFormula=():void=>{
    const formula=selectedFormula();equation.textContent=formula.equation+" — "+formula.description;
    inputs.replaceChildren();
    for(const field of formula.fields??[]){
      const label=document.createElement("label");label.className="analytics-field";
      label.textContent=field.label+" ("+field.unit+")";
      const input=document.createElement("input");input.type=field.id==="shares"?"text":"number";input.step="any";input.dataset.formulaInput=field.id;
      input.placeholder=field.id==="shares"?"40; 35; 25":"Введите значение";
      label.append(input);inputs.append(label);
    }
    if(formula.id==="cagr"){
      const label=document.createElement("label");label.className="analytics-field";label.textContent="Число лет";
      const input=document.createElement("input");input.type="number";input.min="1";input.step="1";input.value="1";input.dataset.formulaInput="periods";label.append(input);inputs.append(label);
    }
  };
  const filteredRows=():Observation[]=>{
    const get=(key:string):string=>(panel.querySelector<HTMLInputElement|HTMLSelectElement>(`[data-filter="${key}"]`)?.value??"").trim();
    const min=Number(get("confidence")||0),from=get("from"),to=get("to");
    return parseObservations(csv.value).filter(row=>(!get("category")||row.category===get("category"))&&(!get("region")||row.region===get("region"))&&(!get("source")||row.source===get("source"))&&row.confidence>=min&&(!from||row.period>=from)&&(!to||row.period<=to)).sort((a,b)=>a.period.localeCompare(b.period));
  };
  const calculate=():void=>{
    const formula=selectedFormula(),rows=filteredRows(),values=rows.map(row=>row.value);
    const params:Record<string,number>={};
    inputs.querySelectorAll<HTMLInputElement>("[data-formula-input]").forEach(input=>{
      if(input.dataset.formulaInput==="shares")return;
      params[input.dataset.formulaInput??""]=Number(input.value);
    });
    let value:number|null;
    if(formula.id==="hhi"){
      const raw=inputs.querySelector<HTMLInputElement>('[data-formula-input="shares"]')?.value??"";
      const shares=raw.split(";").map(v=>Number(v.trim()));
      value=shares.length&&shares.every(v=>Number.isFinite(v)&&v>=0)&&Math.abs(shares.reduce((a,b)=>a+b,0)-100)<0.01?shares.reduce((a,b)=>a+b*b,0):null;
    }else value=formula.calculate(values,params);
    const valid=value!==null&&Number.isFinite(value);
    result.querySelector("strong")!.textContent=valid?new Intl.NumberFormat("ru-RU",{maximumFractionDigits:4}).format(value!)+(formula.id==="growth"||formula.id==="cagr"||formula.id==="inflation"||formula.id==="energy"||formula.id==="unemployment"||formula.id==="cv"||formula.id==="debt-gdp"||formula.id==="fiscal"?"%":formula.id==="mortality"?" / 1 000 чел.":""):"Недостаточно данных";
    result.querySelector("small")!.textContent=formula.family==="standard"?"Наблюдений после фильтрации: "+rows.length+(rows.length?" · "+rows[0].period+" — "+rows[rows.length-1].period:""):"Формула применена к введённым параметрам.";
  };
  family.addEventListener("change",()=>{
    selector.replaceChildren(...formulas.filter(f=>f.family===family.value).map(f=>new Option(f.name,f.id)));
    refreshFormula();calculate();
  });
  selector.replaceChildren(...formulas.filter(f=>f.family==="standard").map(f=>new Option(f.name,f.id)));
  selector.addEventListener("change",()=>{refreshFormula();calculate();});
  csv.addEventListener("input",()=>{refreshFilters();calculate();});
  filters.forEach(filter=>filter.addEventListener("input",calculate));
  calculateButton.addEventListener("click",calculate);
  refreshFilters();refreshFormula();calculate();
}
