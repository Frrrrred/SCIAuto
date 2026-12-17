// Shape of the static receipt for a logged dropna() and complete count pairs.
export const checkedIntegrity = {
  passed:true, assessment:"checked", findingCount:0, findings:[],
  inputCoverage:{analysisCode:true, manuscript:true, baselineBudget:true, benchmarkCoverage:true},
  inputStatus:{
    analysisCode:{state:"valid",parser:"parsed"}, manuscript:{state:"valid"},
    baselineBudget:{state:"valid"}, benchmarkCoverage:{state:"valid"},
  },
  checks:{
    silent_nan_or_inf_drop:"checked", train_test_split_leakage:"not_applicable",
    uncontrolled_multiple_testing:"not_applicable", seed_cherry_picking_or_missing_seed:"not_applicable",
    metric_threshold_posthoc_tuning:"not_applicable", baseline_hyperparam_asymmetry:"checked",
    selective_subset_reporting:"checked",
  },
};
